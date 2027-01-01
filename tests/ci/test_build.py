import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "helper-scripts", "ci"))
import build  # noqa: E402
import images  # noqa: E402

SHA = "0123456789abcdef0123456789abcdef01234567"
D1 = "sha256:" + "1" * 64
D2 = "sha256:" + "2" * 64
D3 = "sha256:" + "3" * 64

COMPOSE = """\
services:
    nginx-mailcow:
      image: ghcr.io/mailcow/nginx:1.30.7-1
    acme-mailcow:
      image: ghcr.io/mailcow/acme:1.99
"""


class PlanTest(unittest.TestCase):
    def test_new_tags_have_to_be_free(self):
        builds = [{"name": "nginx", "old": "1.30.7-1", "tag": "1.30.8-1"}, {"name": "acme", "old": "1.99", "tag": "2.00"}]
        asked = []

        def digest_of(image, user, password):
            asked.append((image, user, password))
            return D1 if image.endswith("acme:2.00") else None

        with mock.patch.object(images, "detect", return_value=(builds, [])):
            found, errors = build.plan("/repo", "a", "b", "owner", "u", "p", digest_of)
        self.assertEqual(found, builds)
        self.assertEqual(errors, ["ghcr.io/owner/acme:2.00 exists already, the pull request needs a new tag"])
        self.assertEqual(asked[0], ("ghcr.io/owner/nginx:1.30.8-1", "u", "p"))

    def test_rule_errors_are_kept(self):
        with mock.patch.object(images, "detect", return_value=([], ["changed without tag"])):
            self.assertEqual(build.plan("/repo", "a", "b", "owner", digest_of=None), ([], ["changed without tag"]))


class BuildTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = self.tmp.name
        base = os.path.join(self.root, "data", "Dockerfiles")
        for directory, dockerfile in (("nginx", "FROM nginx:1.30.7-alpine\n"),
                                      ("acme", "FROM alpine:3.24\nCOPY --from=pm requirements.txt /pm/\n"),
                                      ("pm", None), ("pmx", None), ("backup", "FROM debian\n")):
            os.makedirs(os.path.join(base, directory))
            if dockerfile:
                with open(os.path.join(base, directory, "Dockerfile"), "w") as f:
                    f.write(dockerfile)
        with open(os.path.join(self.root, "docker-compose.yml"), "w") as f:
            f.write(COMPOSE)
        self.calls = []

    def fake_run(self, digest=D1, returncode=0):
        def run(argv, cwd=None):
            self.calls.append((argv, cwd))
            with open(argv[argv.index("--metadata-file") + 1], "w") as f:
                json.dump({"containerimage.digest": digest} if digest else {}, f)
            return subprocess.CompletedProcess(argv, returncode)
        return run

    def test_build_pushes_to_the_ci_package(self):
        result = build.build(self.root, "nginx", "arm64", "owner", SHA, "mailcow-ci", self.fake_run())
        self.assertEqual(result, {"name": "nginx", "arch": "arm64", "digest": D1})
        argv, cwd = self.calls[0]
        self.assertEqual(cwd, self.root)
        self.assertEqual(argv[:4], ["docker", "buildx", "build", "--builder"])
        self.assertEqual(argv[argv.index("--platform") + 1], "linux/arm64")
        self.assertEqual(argv[argv.index("--tag") + 1], f"ghcr.io/owner/ci:nginx-{SHA}-arm64")
        self.assertIn("--no-cache", argv)
        self.assertIn("--provenance=false", argv)
        self.assertEqual(argv[argv.index("--output") + 1], "type=registry,oci-mediatypes=true")
        self.assertNotIn("--build-context", argv)
        self.assertEqual(argv[-1], "data/Dockerfiles/nginx")

    def test_images_of_their_own_workflows(self):
        result = build.build(self.root, "backup", "amd64", "owner", SHA, "mailcow-ci", self.fake_run())
        self.assertEqual(result, {"name": "backup", "arch": "amd64", "digest": D1})
        argv = self.calls[0][0]
        self.assertEqual(argv[argv.index("--tag") + 1], f"ghcr.io/owner/ci:backup-{SHA}-amd64")
        self.assertEqual(argv[-1], "data/Dockerfiles/backup")
        with self.assertRaisesRegex(build.Error, "pmx is no image"):
            build.build(self.root, "pmx", "amd64", "owner", SHA, "mailcow-ci", self.fake_run())

    def test_load_keeps_the_image_local(self):
        result = build.build(self.root, "nginx", "amd64", "owner", SHA, "mailcow-ci", self.fake_run(digest=None),
                             push=False)
        self.assertEqual(result, {"name": "nginx", "arch": "amd64", "image": f"ghcr.io/owner/ci:nginx-{SHA}-amd64"})
        argv = self.calls[0][0]
        self.assertEqual(argv[argv.index("--output") + 1], "type=docker")

    def test_shared_contexts_are_passed(self):
        build.build(self.root, "acme", "amd64", "owner", SHA, "mailcow-ci", self.fake_run())
        argv = self.calls[0][0]
        self.assertEqual(argv[argv.index("--build-context") + 1], "pm=data/Dockerfiles/pm")
        self.assertEqual(argv.count("--build-context"), 1)

    def test_contexts_have_to_be_directories_of_the_checkout(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)

        def move_out(*path):
            os.rename(os.path.join(self.root, *path), os.path.join(outside.name, path[-1]))
            os.symlink(os.path.join(outside.name, path[-1]), os.path.join(self.root, *path))

        move_out("data", "Dockerfiles", "pm")
        with self.assertRaisesRegex(build.Error, "data/Dockerfiles/pm is no directory of the checkout"):
            build.build(self.root, "acme", "amd64", "owner", SHA, "mailcow-ci", self.fake_run())
        build.build(self.root, "nginx", "amd64", "owner", SHA, "mailcow-ci", self.fake_run())
        move_out("data")
        with self.assertRaisesRegex(build.Error, "data/Dockerfiles/nginx is no directory of the checkout"):
            build.build(self.root, "nginx", "amd64", "owner", SHA, "mailcow-ci", self.fake_run())
        self.assertEqual(len(self.calls), 1)

    def test_failures(self):
        with self.assertRaises(build.Error):
            build.build(self.root, "nginx", "amd64", "owner", SHA, "mailcow-ci", self.fake_run(returncode=1))
        with self.assertRaises(images.Error):
            build.build(self.root, "nginx", "amd64", "owner", SHA, "mailcow-ci", self.fake_run(digest=None))
        with self.assertRaises(build.Error):
            build.build(self.root, "pm", "amd64", "owner", SHA, "mailcow-ci", self.fake_run())
        for args in (("nginx", "riscv64", "owner", SHA, "b"), ("nginx", "amd64", "Owner", SHA, "b"),
                     ("nginx", "amd64", "owner", SHA[:12], "b"), ("--push", "amd64", "owner", SHA, "b"),
                     ("nginx", "amd64", "owner", SHA, "--builder")):
            with self.assertRaises((build.Error, images.Error)):
                build.build(self.root, *args, run=self.fake_run())
        self.assertEqual(len(self.calls), 2)


class ManifestTest(unittest.TestCase):
    BUILDS = [{"name": "nginx", "arch": "amd64", "digest": D1}, {"name": "nginx", "arch": "arm64", "digest": D2}]
    AMD64 = {"digest": D1, "platform": {"architecture": "amd64", "os": "linux"}}
    ARM64 = {"digest": D2, "platform": {"architecture": "arm64", "os": "linux", "variant": "v8"}}

    def listed(self, entries=None, annotations=None, reads=None):
        index = {"schemaVersion": 2, "manifests": [self.AMD64, self.ARM64] if entries is None else entries}
        if annotations is not None:
            index["annotations"] = annotations

        def manifest_of(image, user, password, method):
            if reads is not None:
                reads.append((image, user, password, method))
            return D3, index
        return manifest_of

    def test_joins_both_architectures(self):
        calls, reads = [], []

        def run(argv, timeout=None):
            calls.append(argv)
            return 0, ""

        result = build.manifest("nginx", "1.30.8-1", "owner", SHA, self.BUILDS, "u", "p", run, self.listed(reads=reads))
        self.assertEqual(result, {"name": "nginx", "tag": "1.30.8-1", "digest": D3, "amd64": f"ghcr.io/owner/ci@{D1}"})
        self.assertEqual(calls, [["docker", "buildx", "imagetools", "create", "--tag", f"ghcr.io/owner/ci:nginx-{SHA}",
                                  f"ghcr.io/owner/ci@{D1}", f"ghcr.io/owner/ci@{D2}"]])
        self.assertEqual(reads, [(f"ghcr.io/owner/ci:nginx-{SHA}", "u", "p", "GET")])

    def test_annotates_the_sources(self):
        calls = []

        def run(argv, timeout=None):
            calls.append(argv)
            return 0, ""

        source = "f" * 64
        result = build.manifest("nginx", "1.30.8-1", "owner", SHA, self.BUILDS, run=run,
                                manifest_of=self.listed(annotations={"org.mailcow.source": source}), source=source)
        self.assertEqual(result["source"], source)
        self.assertEqual(calls[0][4:8], ["--annotation", f"index:org.mailcow.source={source}", "--tag",
                                         f"ghcr.io/owner/ci:nginx-{SHA}"])
        for bad in ("F" * 64, "f" * 63, "x=y"):
            with self.assertRaises(images.Error):
                build.manifest("nginx", "1.30.8-1", "owner", SHA, self.BUILDS, run=run, manifest_of=None, source=bad)
        self.assertEqual(len(calls), 1)

    def test_rejects_incomplete_or_foreign_builds(self):
        def run(argv, timeout=None):
            raise AssertionError("no push expected")

        for builds in (self.BUILDS[:1], self.BUILDS + self.BUILDS[:1],
                       [self.BUILDS[0], dict(self.BUILDS[1], name="acme")],
                       [self.BUILDS[0], dict(self.BUILDS[1], arch="riscv64")],
                       [self.BUILDS[0], dict(self.BUILDS[1], digest="sha256:abc")], [self.BUILDS[0], "x"]):
            with self.assertRaises((build.Error, images.Error)):
                build.manifest("nginx", "1.30.8-1", "owner", SHA, builds, run=run, manifest_of=None)

    def test_push_failures(self):
        with self.assertRaises(build.Error):
            build.manifest("nginx", "1.30.8-1", "owner", SHA, self.BUILDS, run=lambda argv, timeout: (1, "denied"),
                           manifest_of=None)
        with self.assertRaises(build.Error):
            build.manifest("nginx", "1.30.8-1", "owner", SHA, self.BUILDS, run=lambda argv, timeout: (0, ""),
                           manifest_of=lambda image, user, password, method: None)

    def test_tag_moved_by_another_run_does_not_count(self):
        source = "f" * 64
        attestation = {"digest": D3, "platform": {"architecture": "unknown", "os": "unknown"}}
        for entries, annotations in (
                ([self.AMD64], None),
                ([self.AMD64, self.ARM64, attestation], None),
                ([self.AMD64, dict(self.ARM64, digest=D3)], None),
                ([dict(self.AMD64, digest=D2), dict(self.ARM64, digest=D1)], None),
                ([self.AMD64, self.AMD64, self.ARM64], None),
                ([self.AMD64, dict(self.ARM64, platform={"architecture": "arm64", "os": "windows"})], None),
                ([self.AMD64, dict(self.ARM64, platform={"architecture": ["arm64"], "os": "linux"})], None),
                ([self.AMD64, "x"], None), ("x", None),
                ([self.AMD64, self.ARM64], {"org.mailcow.source": source}), ([self.AMD64, self.ARM64], ["x"])):
            with self.subTest(entries=entries, annotations=annotations), self.assertRaises(build.Error):
                build.manifest("nginx", "1.30.8-1", "owner", SHA, self.BUILDS, run=lambda argv, timeout: (0, ""),
                               manifest_of=self.listed(entries, annotations))
        for annotations in (None, {}, {"org.mailcow.source": "e" * 64}):
            with self.subTest(annotations=annotations), self.assertRaises(build.Error):
                build.manifest("nginx", "1.30.8-1", "owner", SHA, self.BUILDS, run=lambda argv, timeout: (0, ""),
                               manifest_of=self.listed(annotations=annotations), source=source)


class PullTest(unittest.TestCase):
    def write(self, data):
        f = tempfile.NamedTemporaryFile("w", suffix=".json", delete=False)
        self.addCleanup(os.unlink, f.name)
        with f:
            json.dump(data, f)
        return f.name

    def read(self, data):
        path = self.write(data)
        with open(path, "rb") as f:
            return build.read_images(path, "sha256:" + hashlib.sha256(f.read()).hexdigest())

    def test_pulls_and_tags_the_tested_images(self):
        calls = []

        def run(argv, timeout=None):
            calls.append(argv)
            return 0, ""

        items = self.read([{"name": "nginx", "tag": "1.30.8-1", "digest": D3, "amd64": D1}])
        with mock.patch("builtins.print"):
            build.pull(items, "owner", run)
        self.assertEqual(calls, [["docker", "pull", "--quiet", f"ghcr.io/owner/ci@{D3}"],
                                 ["docker", "tag", f"ghcr.io/owner/ci@{D3}", "ghcr.io/mailcow/nginx:1.30.8-1"]])

    def test_rejects_broken_lists(self):
        for data in ({"name": "nginx"}, [{"name": "nginx", "tag": "1.30.8-1"}],
                     [{"name": "nginx", "tag": "-x", "digest": D3}], ["nginx"]):
            with self.assertRaises((build.Error, images.Error)):
                self.read(data)
        self.assertEqual(self.read([]), [])

    def test_only_the_sealed_list(self):
        path = self.write([{"name": "nginx", "tag": "1.30.8-1", "digest": D3}])
        for digest in (D3, D1[7:], ""):
            with self.assertRaises(images.Error):
                build.read_images(path, digest)
        with self.assertRaises(SystemExit), mock.patch("sys.stderr"):
            build.main(["pull", "--images", path])


class LatestTest(unittest.TestCase):
    def setUp(self):
        self.calls, self.registry = [], {}

    def run_cmd(self, argv, timeout=None):
        self.calls.append(argv)
        self.registry[argv[argv.index("--tag") + 1]] = argv[-1].split("@")[1]
        return 0, ""

    def digest_of(self, image, user, password):
        return self.registry.get(image)

    def test_copies_the_build_by_digest(self):
        self.registry["ghcr.io/owner/backup:latest"] = D1
        self.assertEqual(build.latest("backup", "owner", D2, "u", "p", self.run_cmd, self.digest_of),
                         "ghcr.io/owner/backup:latest")
        self.assertEqual(self.calls, [["docker", "buildx", "imagetools", "create", "--tag",
                                       "ghcr.io/owner/backup:latest", f"ghcr.io/owner/ci@{D2}"]])

    def test_failures(self):
        for args, text in ((("nginx", "owner", D1), "fixed tags"), (("backup", "owner", "latest"), "invalid digest"),
                           (("backup", "Owner", D1), "invalid owner"), (("backup", "owner", D1 + "\n"), "invalid")):
            with self.assertRaisesRegex((build.Error, images.Error), text):
                build.latest(*args, run=self.run_cmd, digest_of=self.digest_of)
        self.assertEqual(self.calls, [])
        with self.assertRaisesRegex(build.Error, "failed: denied"):
            build.latest("backup", "owner", D1, run=lambda argv, timeout=None: (1, "denied"), digest_of=self.digest_of)
        with self.assertRaisesRegex(build.Error, f"has digest {D3}, the build was {D1}"):
            build.latest("backup", "owner", D1, run=lambda argv, timeout=None: (0, ""),
                         digest_of=lambda image, user, password: D3)


class MainTest(unittest.TestCase):
    def test_owner_comes_from_the_repository(self):
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": "Some-Owner/mailcow-dockerized"}):
            self.assertEqual(build.owner_from_env(), "some-owner")
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY": ""}):
            with self.assertRaises(images.Error):
                build.owner_from_env()


if __name__ == "__main__":
    unittest.main()
