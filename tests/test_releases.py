"""Offline release-policy tests. No containers, registry writes or host recipes."""
from contextlib import redirect_stdout
import io
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import architectures
import artifacts
import publish
import notify

D1 = "sha256:" + "a" * 64
D2 = "sha256:" + "b" * 64


def index(members, month="2026-03"):
    descriptors = []
    for name, digest in members.items():
        parts = name.split("/")
        platform = {"os": parts[0], "architecture": parts[1]}
        if len(parts) == 3:
            platform["variant"] = parts[2]
        descriptors.append({"platform": platform, "digest": digest})
    return {"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json",
            "manifests": descriptors,
            "annotations": {publish.MONTH_ANNOTATION: month}}


class Catalog(unittest.TestCase):
    def test_available_runner_selection_and_gates(self):
        rows = architectures.plan("all", "2026-03")["matrix"]["include"]
        self.assertEqual([row["architecture"] for row in rows], list(architectures.TARGETS))
        self.assertEqual([row["architecture"] for row in rows if not row["blocked"]],
                         list(architectures.TARGETS))
        self.assertTrue(all(row["runner"] == "ubuntu-24.04" for row in rows if row["blocked"]))
        arm = next(row for row in rows if row["architecture"] == "armv7h")
        self.assertEqual((arm["execution"], arm["runner"], arm["emulator"]),
                         ("emulated", "ubuntu-24.04", "arm"))
        enabled = architectures.plan("all", "2026-03", enable_armv7=True)["matrix"]["include"]
        self.assertEqual([row["architecture"] for row in enabled if not row["blocked"]],
                         list(architectures.TARGETS))
        arm = next(row for row in enabled if row["architecture"] == "armv7h")
        self.assertEqual(arm["execution"], "native")
        self.assertEqual(arm["runner"], ["self-hosted", "Linux", "arch-images-armv7"])
        self.assertEqual(architectures.target("armv7h")["platform"], "linux/arm/v7")
        for name in ("riscv64", "powerpc64le"):
            with self.subTest(name=name):
                self.assertEqual(architectures.target(name)["bootstrap"], "signed-packages")
                row = architectures.plan(name, "2026-03")["matrix"]["include"][0]
                self.assertFalse(row["blocked"])
                self.assertEqual(row["execution"], "emulated")
        with self.assertRaises(ValueError):
            architectures.plan("aarch64,aarch64", "2026-03")
        with self.assertRaises(ValueError):
            architectures.plan("unknown", "2026-03")
        self.assertEqual(architectures.plan("armv7h", "2026-03")["matrix"]["include"][0]["execution"],
                         "emulated")

    def test_month_validation(self):
        for value in ("2026-00", "2026-13", "26-03", "2026-3", "2026-03\n", "0000-03"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                architectures.release_month(value)

    def test_target_environment_included_in_context(self):
        self.assertIn("!target.env", (ROOT / ".dockerignore").read_text())
        self.assertIn("COPY target.env", (ROOT / "Dockerfile").read_text())


class ReleasePolicy(unittest.TestCase):
    def test_additive_backfill_and_explicit_refresh(self):
        old = {"linux/arm64": D1}
        incoming = {"linux/arm64": D2, "linux/arm/v7": D2}
        self.assertEqual(publish.merge_members(old, incoming),
                         {"linux/arm64": D1, "linux/arm/v7": D2})
        self.assertEqual(publish.merge_members(old, incoming, True), incoming)
        self.assertEqual(publish.merge_members(old, {}), old)

    def test_platform_validation(self):
        members = {"linux/arm64": D1, "linux/arm/v7": D2}
        self.assertEqual(publish.index_members(index(members)), members)
        explicit_v8 = index({"linux/arm64/v8": D1})
        self.assertEqual(publish.index_members(explicit_v8), {"linux/arm64": D1})
        bad = [
            index({}), index({"linux/386": D1}),
            index({"linux/arm": D1}), index({"linux/arm64": "bad"}),
            {"mediaType": "application/vnd.oci.image.manifest.v1+json"},
        ]
        duplicate = index({"linux/arm64": D1})
        duplicate["manifests"] *= 2
        bad.append(duplicate)
        for value in bad:
            with self.subTest(value=value), self.assertRaises((RuntimeError, KeyError)):
                publish.index_members(value)

    def test_historical_backfill_never_moves_latest(self):
        self.assertFalse(publish.latest_allowed(index({"linux/arm64": D1}, "2026-04"),
                                               "2026-03", "2026-04"))
        self.assertTrue(publish.latest_allowed(index({"linux/arm64": D1}, "2026-03"),
                                              "2026-03", "2026-04"))
        self.assertFalse(publish.latest_allowed({}, "2026-03", "2026-04"))
        self.assertTrue(publish.latest_allowed({}, "2026-04", "2026-04"))

    def test_registry_absence_fails_closed(self):
        for error, absent in (
            ("ERROR: manifest unknown", True),
            ("ERROR: image: not found", True),
            ("ERROR: unauthorized: manifest unknown", False),
            ("ERROR: TLS connection failed", False),
            ("ERROR: 404 page not found", False),
            ("ERROR: executable not found", False),
        ):
            result = subprocess.CompletedProcess([], 1, "", error)
            with self.subTest(error=error), patch.object(publish.subprocess, "run", return_value=result):
                if absent:
                    self.assertIsNone(publish.read_manifest("example"))
                else:
                    with self.assertRaises(RuntimeError):
                        publish.read_manifest("example")

    def test_immutable_preflight(self):
        with patch.object(publish, "read_manifest", return_value=index({"linux/arm64": D1})):
            with self.assertRaisesRegex(RuntimeError, "Refusing to overwrite"):
                publish.immutable_absent("example")

    def test_index_create_validates_registry_result(self):
        intended = index({"linux/arm64": D1})
        payload = json.dumps(intended, indent=2) + "\n"
        expected = "sha256:" + hashlib.sha256(payload.encode()).hexdigest()
        bad_values = [index({"linux/arm/v7": D2}), index({"linux/arm64": D1}, "2026-04"),
                      {**intended, "mediaType": "application/vnd.docker.distribution.manifest.list.v2+json"},
                      None]
        for value in bad_values:
            with self.subTest(value=value), \
                    patch.object(publish, "run", return_value=json.dumps(intended)), \
                    patch.object(publish, "manifest_digest", return_value=expected), \
                    patch.object(publish, "read_manifest", return_value=value):
                with self.assertRaisesRegex(RuntimeError, "published index"):
                    publish.create_index("example:revision", "example", {"linux/arm64": D1}, "2026-03")

    def test_annotated_oci_index_preserves_docker_oci_and_mixed_children(self):
        docker = "application/vnd.docker.distribution.manifest.v2+json"
        oci = "application/vnd.oci.image.manifest.v1+json"
        for types in ((docker,), (docker, docker), (oci,), (oci, oci), (docker, oci)):
            members = {"linux/arm64": D1}
            if len(types) == 2:
                members["linux/arm/v7"] = D2
            resolved = index(members)
            resolved.pop("annotations")
            if all(kind == docker for kind in types):
                resolved["mediaType"] = "application/vnd.docker.distribution.manifest.list.v2+json"
            for descriptor, kind in zip(resolved["manifests"], types):
                descriptor.update(mediaType=kind, size=1234)
            uploaded = {**resolved, "mediaType": publish.OCI_INDEX,
                        "annotations": {publish.MONTH_ANNOTATION: "2026-03"}}
            payload = json.dumps(uploaded, indent=2) + "\n"
            digest = "sha256:" + hashlib.sha256(payload.encode()).hexdigest()
            with self.subTest(types=types), \
                    patch.object(publish, "run", return_value=json.dumps(resolved)) as command, \
                    patch.object(publish, "manifest_digest", return_value=digest), \
                    patch.object(publish, "read_manifest", return_value=uploaded):
                self.assertEqual(publish.create_index("example:revision", "example", members, "2026-03"),
                                 "example@" + digest)
                self.assertEqual(command.call_args_list[0].args,
                                 ("docker", "buildx", "imagetools", "create", "--dry-run",
                                  "--prefer-index=true", *("example@" + d for d in members.values())))
                self.assertEqual(command.call_args_list[1].args,
                                 ("regctl", "manifest", "put", "--content-type",
                                  publish.OCI_INDEX, "example:revision"))
                self.assertEqual(command.call_args_list[1].kwargs, {"input": payload})
                self.assertEqual(uploaded["manifests"], resolved["manifests"])

    def test_invalid_resolved_index_is_not_uploaded(self):
        for resolved in (index({"linux/arm/v7": D2}), index({}),
                         {"mediaType": "application/vnd.oci.image.manifest.v1+json"},
                         {**index({"linux/arm64": D1}), "schemaVersion": 1}):
            with self.subTest(resolved=resolved), \
                    patch.object(publish, "run", return_value=json.dumps(resolved)) as command, \
                    patch.object(publish, "manifest_digest") as digest:
                with self.assertRaises(RuntimeError):
                    publish.create_index("example:revision", "example", {"linux/arm64": D1}, "2026-03")
                self.assertEqual(command.call_count, 1)
                digest.assert_not_called()

    def test_uploaded_index_digest_mismatch_fails_closed(self):
        with patch.object(publish, "run", return_value=json.dumps(index({"linux/arm64": D1}))), \
                patch.object(publish, "manifest_digest", return_value=D2), \
                patch.object(publish, "read_manifest") as read:
            with self.assertRaisesRegex(RuntimeError, "published index digest"):
                publish.create_index("example:revision", "example", {"linux/arm64": D1}, "2026-03")
            read.assert_not_called()

    def test_registry_client_receives_manifest_on_stdin_and_propagates_errors(self):
        result = subprocess.CompletedProcess([], 0, "", "")
        with patch.object(publish.subprocess, "run", return_value=result) as command:
            publish.run("regctl", "manifest", "put", "example:revision", input='{"schemaVersion": 2}\n')
            self.assertEqual(command.call_args.kwargs["input"], '{"schemaVersion": 2}\n')
            self.assertTrue(command.call_args.kwargs["text"])
        result = subprocess.CompletedProcess([], 1, "", "denied")
        with patch.object(publish.subprocess, "run", return_value=result):
            with self.assertRaisesRegex(RuntimeError, "regctl manifest failed: denied"):
                publish.run("regctl", "manifest", "put", "example:revision", input="{}")

    def test_registry_client_is_checksum_pinned_and_publication_only(self):
        workflow = (ROOT / ".github/workflows/publish.yml").read_text()
        builds, publication = workflow.split("\n  publish:", 1)
        self.assertNotIn("regctl", builds)
        self.assertIn("releases/download/v0.12.1/regctl-linux-amd64", publication)
        self.assertIn("8dce4cda2c628b0eda89665f7dbaf7fbbeeef0a9cd4b248a31d310ecad447fe6", publication)
        self.assertLess(publication.index("sha256sum --check --strict"), publication.index("chmod +x"))
        self.assertIn("--proto '=https' --proto-redir '=https'", publication)

    def test_index_provenance_references_each_child(self):
        with patch.dict(publish.os.environ, {"GITHUB_SHA": "a" * 40, "GITHUB_RUN_ID": "123"}):
            value = publish.index_predicate("example", "base", "2026-03",
                                            {"linux/arm64": D1, "linux/arm/v7": D2}, "revision")
        dependencies = value["buildDefinition"]["resolvedDependencies"]
        self.assertEqual({d["uri"] for d in dependencies}, {"example@" + D1, "example@" + D2})

    def test_child_publication_checks_tested_config_before_signing(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            (directory / "base.id").write_text(D1 + "\n")
            (directory / "provenance.json").write_text("{}")

            def command(*args):
                if args[:3] == ("docker", "image", "inspect"):
                    return json.dumps([{"Os": "linux", "Architecture": "arm64", "Id": D1}])
                if args[0] == "python3":
                    return "{}"
                return ""

            with patch.object(publish, "immutable_absent"), \
                    patch.object(publish, "run", side_effect=command), \
                    patch.object(publish, "manifest_digest", return_value=D2), \
                    patch.object(publish, "read_manifest", return_value={"config": {"digest": D1}}), \
                    patch.object(publish, "sign_and_attest") as sign:
                self.assertEqual(publish.publish_child("example", "aarch64", "base",
                                                      directory, "revision", directory), D2)
                sign.assert_called_once()
            with patch.object(publish, "immutable_absent"), \
                    patch.object(publish, "run", side_effect=command), \
                    patch.object(publish, "manifest_digest", return_value=D2), \
                    patch.object(publish, "read_manifest", return_value={"config": {"digest": D2}}), \
                    patch.object(publish, "sign_and_attest") as sign:
                with self.assertRaisesRegex(RuntimeError, "tested image configuration"):
                    publish.publish_child("example", "aarch64", "base", directory, "revision", directory)
                sign.assert_not_called()


class Publisher(unittest.TestCase):
    """Exercise publication ordering/merging with in-memory registry doubles."""
    def exercise(self, refresh=False, latest_month="2026-04", fail_sign=False, first=False):
        image = "example"
        new_base = "sha256:" + "c" * 64
        new_devel = "sha256:" + "d" * 64
        registry = {
            f"{image}:base-2026-03": index({"linux/arm64": D1}),
            f"{image}:base-devel-2026-03": index({"linux/arm64": D2}),
            f"{image}@{D1}": index({"linux/arm64": D1}),
            f"{image}@{D2}": index({"linux/arm64": D2}),
            f"{image}:base": index({"linux/arm64": D1}, latest_month),
            f"{image}:base-devel": index({"linux/arm64": D2}, latest_month),
        }
        aliases = {f"{image}:base-2026-03": D1, f"{image}:base-devel-2026-03": D2}
        if first:
            del registry[f"{image}:base-2026-03"]
            del registry[f"{image}:base-devel-2026-03"]
        events = []
        created = {}

        def read(reference):
            return registry.get(reference)

        def digest(reference):
            return aliases[reference]

        def child(*args):
            events.append(("child", args[1], args[2]))
            return D2

        def create(reference, repo, members, month):
            created[reference] = dict(members)
            variant = "base-devel" if ":base-devel-" in reference else "base"
            value = new_devel if variant == "base-devel" else new_base
            pinned = repo + "@" + value
            registry[pinned] = index(members, month)
            return pinned

        def sign(reference, predicate, work, name):
            events.append(("sign", name))
            if fail_sign and name == "base-devel-index":
                raise RuntimeError("simulated signature failure")

        def command(*args):
            events.append(("command", args))
            if args[:4] == ("docker", "buildx", "imagetools", "create"):
                alias = args[args.index("--tag") + 1]
                pinned = args[-1]
                registry[alias] = registry[pinned]
                aliases[alias] = pinned.split("@")[1]
            return ""

        with tempfile.TemporaryDirectory() as temp, \
                patch.object(publish, "read_manifest", side_effect=read), \
                patch.object(publish, "manifest_digest", side_effect=digest), \
                patch.object(publish, "verify_signature") as verify, \
                patch.object(publish, "publish_child", side_effect=child), \
                patch.object(publish, "create_index", side_effect=create), \
                patch.object(publish, "sign_and_attest", side_effect=sign), \
                patch.object(publish, "run", side_effect=command), \
                patch.dict(publish.os.environ, {"GITHUB_SHA": "a" * 40, "GITHUB_RUN_ID": "123"}, clear=True), \
                redirect_stdout(io.StringIO()):
            if fail_sign:
                with self.assertRaisesRegex(RuntimeError, "simulated signature"):
                    publish.publish_repository(image, {"aarch64": Path(temp), "armv7h": Path(temp)},
                                               "2026-03", refresh, "revision", Path(temp))
            else:
                found = {"aarch64": Path(temp)} if first else {"aarch64": Path(temp), "armv7h": Path(temp)}
                publish.publish_repository(image, found,
                                           "2026-03", refresh, "revision", Path(temp))
            self.assertEqual(verify.call_count, 0 if first else 4)
        return created, events, registry

    def test_partial_backfill_keeps_previous_children_and_latest(self):
        created, events, registry = self.exercise()
        self.assertEqual(created["example:base-revision"], {"linux/arm64": D1, "linux/arm/v7": D2})
        self.assertEqual(created["example:base-devel-revision"], {"linux/arm64": D2, "linux/arm/v7": D2})
        children = [event for event in events if event[0] == "child"]
        self.assertEqual(children, [("child", "armv7h", "base"), ("child", "armv7h", "base-devel")])
        self.assertEqual(registry["example:base"]["annotations"][publish.MONTH_ANNOTATION], "2026-04")
        self.assertEqual(publish.index_members(registry["example:2026-03"]),
                         {"linux/arm64": D1, "linux/arm/v7": D2})
        first_alias = next(i for i, event in enumerate(events) if event[0] == "command")
        self.assertTrue(all(events.index(("sign", name)) < first_alias
                            for name in ("base-index", "base-devel-index")))

    def test_explicit_refresh_and_current_release_update_latest(self):
        created, events, registry = self.exercise(refresh=True, latest_month="2026-03")
        self.assertEqual(created["example:base-revision"]["linux/arm64"], D2)
        self.assertEqual(publish.index_members(registry["example:base"]),
                         {"linux/arm64": D2, "linux/arm/v7": D2})
        self.assertEqual(len([event for event in events if event[0] == "child"]), 4)

    def test_signature_failure_moves_no_aliases(self):
        _, events, registry = self.exercise(fail_sign=True)
        self.assertFalse(any(event[0] == "command" for event in events))
        self.assertEqual(publish.index_members(registry["example:base-2026-03"]), {"linux/arm64": D1})

    def test_first_partial_release_contains_only_successful_architecture(self):
        created, _, registry = self.exercise(first=True)
        self.assertEqual(created["example:base-revision"], {"linux/arm64": D2})
        self.assertEqual(publish.index_members(registry["example:base-devel-2026-03"]), {"linux/arm64": D2})

    def test_all_catalog_platforms_merge_when_their_adapters_are_reviewed(self):
        # Policy test only: does not assert that currently gated adapters work.
        catalog = {name: {key: value for key, value in target.items() if key != "blocked"}
                   for name, target in architectures.TARGETS.items()}
        members = {target["platform"]: D2 for target in catalog.values()}
        with patch.object(publish, "TARGETS", catalog):
            self.assertEqual(publish.index_members(index(members)), members)
            self.assertEqual(publish.merge_members({"linux/arm64": D1}, members),
                             {**members, "linux/arm64": D1})


class PartialArtifacts(unittest.TestCase):
    def fixture(self, root, name="aarch64"):
        directory = root / f"tested-images-{name}"
        directory.mkdir()
        selected = architectures.target(name)
        for variant in ("base", "base-devel"):
            (directory / f"{variant}.id").write_text(D1 + "\n")
            (directory / f"{variant}.tar.gz").write_bytes(b"offline fixture, not a Docker archive")
        value = {
            "schema_version": 1, "architecture": name, "distribution": selected["distribution"],
            "platform": selected["platform"], "rootfs_url": selected["rootfs_url"],
            "signature_url": selected["rootfs_url"] + ".sig",
            "signer_primary_fingerprint": selected["fingerprint"],
            **{field: "a" * 64 for field in ("rootfs_sha256", "signature_sha256",
                                           "public_key_sha256", "sanitized_rootfs_sha256")},
        }
        (directory / "provenance.json").write_text(json.dumps(value))
        (directory / "checksums.json").write_text(json.dumps(
            {name: artifacts.digest(directory / name) for name in artifacts.FILES}))
        return directory

    def test_partial_success_and_no_success(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(RuntimeError, "No architecture passed"):
                publish.verify_artifacts(root)
            self.fixture(root)
            self.assertEqual(set(publish.verify_artifacts(root)), {"aarch64"})
            self.fixture(root, "x86_64")
            self.assertEqual(set(publish.verify_artifacts(root)), {"aarch64", "x86_64"})

    def test_mislabeled_and_incomplete_artifact_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            directory = self.fixture(root)
            renamed = root / "tested-images-armv7h"
            directory.rename(renamed)
            with self.assertRaises(RuntimeError):
                publish.verify_artifacts(root)
            renamed.rename(directory)
            (directory / "base-devel.tar.gz").unlink()
            with self.assertRaises(RuntimeError):
                publish.verify_artifacts(root)

    def test_execution_mode_is_validated_before_publication(self):
        for architecture, execution, accepted in (
            ("armv7h", "native", True), ("armv7h", "emulated", True),
            ("armv7h", "unknown", False), ("x86_64", "emulated", False),
        ):
            with self.subTest(architecture=architecture, execution=execution), \
                    tempfile.TemporaryDirectory() as temp:
                directory = self.fixture(Path(temp), architecture)
                path = directory / "provenance.json"
                value = json.loads(path.read_text())
                value["execution_mode"] = execution
                if architecture == "armv7h" and execution == "emulated":
                    from test_vm import record
                    value["emulation"] = record()
                path.write_text(json.dumps(value))
                if accepted:
                    artifacts.check_metadata(directory)
                else:
                    with self.assertRaises(RuntimeError):
                        artifacts.check_metadata(directory)


class Notifications(unittest.TestCase):
    def needs(self, selection="all"):
        return {
            "offline": {"result": "success"},
            "prepare": {"result": "success", "outputs": {
                "matrix": json.dumps(architectures.plan(selection, "2026-12")["matrix"])}},
            "build": {"result": "failure"},
            "publish": {"result": "success"},
        }

    def test_partial_publication_notifies_every_unsuccessful_target(self):
        jobs = [{"name": f"build ({name})", "conclusion": result, "steps": []}
                for name, result in (("x86_64", "failure"), ("aarch64", "success"),
                                     ("armv7h", "failure"), ("riscv64", "failure"),
                                     ("powerpc64le", "failure"))]
        failed, body = notify.report(jobs, self.needs(), "2026-12", "123", "2")
        self.assertTrue(failed)
        self.assertIn("publish: success", body)
        self.assertIn("architectures=x86_64,armv7h,riscv64,powerpc64le", body)
        self.assertIn("release_month=2026-12", body)
        self.assertIn("refresh=false", body)
        self.assertIn("/attempts/2", body)
        self.assertIn("See run logs", body)

    def test_successful_targeted_backfill_does_not_notify_unselected_platforms(self):
        needs = self.needs("aarch64")
        needs["build"]["result"] = "success"
        failed, body = notify.report([{"name": "build (aarch64)", "conclusion": "success"}],
                                     needs, "2026-12", "123", "1")
        self.assertFalse(failed)
        self.assertNotIn("riscv64", body)

    def test_emulated_success_is_not_reported_as_native(self):
        needs = self.needs("armv7h")
        needs["build"]["result"] = "success"
        failed, body = notify.report([{"name": "build (armv7h)", "conclusion": "success"}],
                                     needs, "2026-12", "123", "1")
        self.assertFalse(failed)
        self.assertIn("uploaded (emulated)", body)

    def test_publication_and_preparation_failures_are_not_silent(self):
        for phase in ("publish", "prepare", "offline"):
            needs = self.needs("aarch64")
            needs["build"]["result"] = "success"
            needs[phase]["result"] = "failure"
            with self.subTest(phase=phase):
                failed, body = notify.report([{"name": "build (aarch64)", "conclusion": "success"}],
                                             needs, "2026-12", "123", "1")
                self.assertTrue(failed)
                self.assertIn(phase + ": failure", body)

    def test_missing_job_and_untrusted_step_text(self):
        failed, body = notify.report([], self.needs("aarch64"), "2026-12", "123", "1")
        self.assertTrue(failed)
        self.assertIn("not run", body)
        failed, body = notify.report([{"name": "build (aarch64)", "conclusion": "failure",
                                      "steps": [{"name": "@someone | <script>",
                                                 "conclusion": "failure"}]}],
                                     self.needs("aarch64"), "2026-12", "123", "1")
        self.assertNotIn("@someone", body)
        self.assertNotIn("<script>", body)

    def test_notification_is_main_only_and_has_separate_permissions(self):
        text = (ROOT / ".github/workflows/publish.yml").read_text()
        builds = text.split("\n  publish:", 1)[0]
        notification = text.split("\n  notify:", 1)[1]
        self.assertNotIn("issues: write", builds)
        self.assertIn("issues: write", notification)
        self.assertIn("actions: read", notification)
        self.assertNotIn("packages: write", notification)
        self.assertIn("always() && !cancelled()", notification)
        self.assertIn("github.event_name != 'pull_request'", notification)
        self.assertIn("github.ref == 'refs/heads/main'", notification)

    def test_emulation_is_immutable_and_ci_only(self):
        text = (ROOT / ".github/workflows/publish.yml").read_text()
        self.assertIn("docker/setup-qemu-action@c7c53464625b32c7a7e944ae62b3e17d2b600130", text)
        self.assertIn("tonistiigi/binfmt@sha256:400a4873b838d1b89194d982c45e5fb3cda4593fbfd7e08a02e76b03b21166f0", text)
        self.assertIn("if: matrix.execution == 'emulated' && matrix.blocked == ''", text)
        self.assertIn("BUILD_EXECUTION: ${{ matrix.execution }}", text)
        self.assertNotIn("setup-qemu", text.split("\n  publish:", 1)[1])
        for path in (ROOT / "scripts").glob("*.sh"):
            self.assertNotIn("binfmt", path.read_text())

    def test_preparation_without_matrix_reports_missing_architectures(self):
        needs = self.needs()
        needs["prepare"] = {"result": "failure", "outputs": {"matrix": ""}}
        failed, body = notify.report([], needs, "unresolved", "123", "1")
        self.assertTrue(failed)
        for name in architectures.TARGETS:
            self.assertIn(f"`{name}`", body)
        self.assertIn("release_month=YYYY-MM", body)

    def test_issue_mentions_owner_and_deduplicates_current_attempt(self):
        environment = {
            "GITHUB_REPOSITORY": notify.REPOSITORY, "GITHUB_REF": "refs/heads/main",
            "GITHUB_EVENT_NAME": "push", "GITHUB_RUN_ID": "123", "GITHUB_RUN_ATTEMPT": "2",
            "RELEASE_MONTH": "2026-12", "JOB_RESULTS": json.dumps(self.needs()),
        }
        for existing in (False, True):
            responses = [[{"jobs": []}],
                         [[{"body": "<!-- arch-image-failure:123:2 -->"}]] if existing else [[]],
                         {"html_url": "https://github.com/example/issue"}]
            with self.subTest(existing=existing), patch.dict(notify.os.environ, environment, clear=True), \
                    patch.object(notify, "api", side_effect=responses) as api, \
                    redirect_stdout(io.StringIO()):
                notify.main()
                self.assertEqual(api.call_count, 2 if existing else 3)
                self.assertIn("/attempts/2/jobs?", api.call_args_list[0].args[0])
                if not existing:
                    self.assertIn("@merlos", api.call_args_list[-1].args[1]["body"])

    def test_pull_requests_cannot_create_notifications(self):
        with patch.dict(notify.os.environ, {"GITHUB_EVENT_NAME": "pull_request"}, clear=True), \
                patch.object(notify, "api") as api:
            with self.assertRaisesRegex(RuntimeError, "trusted main"):
                notify.main()
            api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
