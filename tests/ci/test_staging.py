import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "helper-scripts", "ci"))
import images  # noqa: E402
import staging  # noqa: E402

D1 = "sha256:" + "1" * 64
D2 = "sha256:" + "2" * 64

COMPOSE = """\
services:
    nginx-mailcow:
      image: ghcr.io/mailcow/nginx:1.30.7-1
    acme-mailcow:
      image: ghcr.io/mailcow/acme:1.99
    unbound-mailcow:
      image: ghcr.io/mailcow/unbound:1.26.2-1
"""
OLEFY = "    olefy-mailcow:\n      image: ghcr.io/mailcow/olefy:1.16\n"


class Repo(unittest.TestCase):
    """master as released, staging branched off it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = self.tmp.name
        self.git("init", "-q", "-b", "master")
        self.git("config", "user.email", "ci@example.org")
        self.git("config", "user.name", "ci")
        self.compose = COMPOSE
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.7-alpine\n")
        self.write("data/Dockerfiles/acme/Dockerfile", "FROM alpine:3.24\nCOPY --from=pm requirements.txt /tmp/\n")
        self.write("data/Dockerfiles/unbound/Dockerfile", "FROM alpine:3.24\n")
        self.write("data/Dockerfiles/pm/requirements.txt", "redis\n")
        self.commit()
        self.git("checkout", "-q", "-b", "staging")

    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        return subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True, text=True,
                              env=env).stdout

    def write(self, path, text):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def commit(self, *tags, extra=""):
        for old, new in tags:
            self.compose = self.compose.replace(old, new)
        self.compose += extra
        self.write("docker-compose.yml", self.compose)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "change")
        return self.git("rev-parse", "HEAD").strip()

    def source(self, name, ref="staging"):
        return images.image_source(self.repo, ref, name, {"nginx", "acme", "unbound", "olefy"})


class SurveyTest(Repo):
    def test_released_and_open_tags(self):
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\n")
        self.commit(("nginx:1.30.7-1", "nginx:1.30.8-1"), ("unbound:1.26.2-1", "unbound:1.26.2-2"))
        found = staging.survey(self.repo, "master", "staging")
        self.assertEqual({name: (e["tag"], e["master"], e["error"]) for name, e in found.items()}, {
            "acme": ("1.99", "1.99", None), "nginx": ("1.30.8-1", "1.30.7-1", None),
            "unbound": ("1.26.2-2", "1.26.2-1", None)})
        self.assertEqual(found["nginx"]["source"], self.source("nginx"))
        self.assertNotEqual(found["nginx"]["source"], self.source("nginx", "master"))

    def test_released_tags_keep_their_sources_and_open_tags_are_newer(self):
        self.write("data/Dockerfiles/pm/requirements.txt", "redis==7\n")
        self.commit(("nginx:1.30.7-1", "nginx:1.30.6-3"), ("unbound:1.26.2-1", "unbound:latest"))
        found = staging.survey(self.repo, "master", "staging")
        self.assertIn("data/Dockerfiles/acme differs from master, which released ghcr.io/mailcow/acme:1.99",
                      found["acme"]["error"])
        self.assertEqual(found["nginx"]["error"], "ghcr.io/mailcow/nginx:1.30.6-3 has to be newer than 1.30.7-1, "
                                                  "the tag of master")
        self.assertIn("has to be newer", found["unbound"]["error"])

    def test_new_images(self):
        self.write("data/Dockerfiles/olefy/Dockerfile", "FROM alpine:3.24\n")
        self.commit(extra=OLEFY + "    watchdog-mailcow:\n      image: ghcr.io/mailcow/watchdog:2.10\n")
        found = staging.survey(self.repo, "master", "staging")
        self.assertEqual((found["olefy"]["master"], found["olefy"]["error"]), (None, None))
        self.assertEqual(found["watchdog"]["error"], "ghcr.io/mailcow/watchdog has no folder data/Dockerfiles/watchdog")


class CheckTest(Repo):
    def test_images_the_pull_request_changes(self):
        base = self.commit(("nginx:1.30.7-1", "nginx:1.30.6-1"))
        self.git("checkout", "-q", "-b", "feature")
        self.write("data/Dockerfiles/unbound/Dockerfile", "FROM alpine:3.24\nRUN true\n")
        self.write("data/Dockerfiles/pm/requirements.txt", "redis==7\n")
        head = self.commit(("unbound:1.26.2-1", "unbound:1.26.3-1"))
        builds, errors = staging.check(self.repo, "master", base, head)
        self.assertEqual(builds, [{"name": "unbound", "tag": "1.26.3-1"}])
        self.assertEqual(len(errors), 1)
        self.assertIn("ghcr.io/mailcow/acme:1.99", errors[0])

    def test_open_tags_may_change_without_a_new_tag(self):
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\n")
        base = self.commit(("nginx:1.30.7-1", "nginx:1.30.8-1"))
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\nRUN true\n")
        head = self.commit()
        self.assertEqual(staging.check(self.repo, "master", base, head), ([{"name": "nginx", "tag": "1.30.8-1"}], []))
        self.assertEqual(staging.check(self.repo, "master", head, head), ([], []))


class PlanTest(Repo):
    def setUp(self):
        super().setUp()
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\n")
        self.commit(("nginx:1.30.7-1", "nginx:1.30.8-1"), ("unbound:1.26.2-1", "unbound:1.26.3-1"))
        self.registry = {}
        self.asked = []

    def lookup(self, image, user, password):
        self.asked.append((image, user, password))
        return self.registry.get(image)

    def plan(self, refresh=False):
        return staging.plan(self.repo, "master", "staging", "owner", refresh, "u", "p", self.lookup)

    def built(self, name, tag, source):
        self.registry[f"ghcr.io/owner/{name}:{tag}"] = {"digest": D1, "annotations": {"org.mailcow.source": source}}

    def test_missing_and_changed_open_tags_are_built(self):
        self.built("unbound", "1.26.3-1", self.source("unbound"))
        self.assertEqual(self.plan(), ([{"name": "nginx", "tag": "1.30.8-1", "source": self.source("nginx")}], []))
        self.assertEqual([a[0] for a in self.asked], ["ghcr.io/owner/nginx:1.30.8-1", "ghcr.io/owner/unbound:1.26.3-1"])
        self.assertEqual(self.asked[0][1:], ("u", "p"))
        self.built("nginx", "1.30.8-1", self.source("nginx"))
        self.assertEqual(self.plan(), ([], []))
        self.built("nginx", "1.30.8-1", "0" * 64)
        self.registry["ghcr.io/owner/unbound:1.26.3-1"] = {"digest": D1, "annotations": {}}
        self.assertEqual([b["name"] for b in self.plan()[0]], ["nginx", "unbound"])

    def test_refresh_builds_every_open_tag(self):
        self.built("nginx", "1.30.8-1", self.source("nginx"))
        self.built("unbound", "1.26.3-1", self.source("unbound"))
        self.assertEqual([b["name"] for b in self.plan(refresh=True)[0]], ["nginx", "unbound"])

    def test_tags_of_new_images_from_elsewhere_stay(self):
        self.write("data/Dockerfiles/olefy/Dockerfile", "FROM alpine:3.24\n")
        self.commit(extra=OLEFY)
        self.registry["ghcr.io/owner/olefy:1.16"] = {"digest": D1, "annotations": {}}
        builds, errors = self.plan()
        self.assertEqual(errors, ["ghcr.io/owner/olefy:1.16 exists and was not built by staging, "
                                  "olefy needs another tag"])
        self.assertNotIn("olefy", [b["name"] for b in builds])
        self.built("olefy", "1.16", "0" * 64)
        self.assertEqual(self.plan(refresh=True)[1], [])

    def test_errors_of_staging(self):
        self.commit(("nginx:1.30.8-1", "nginx:1.30.6-1"))
        builds, errors = self.plan()
        self.assertEqual([b["name"] for b in builds], ["unbound"])
        self.assertEqual(len(errors), 1)


class PublishTest(PlanTest):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.digests = {}

    def run_cmd(self, argv, timeout=None):
        self.calls.append(argv)
        self.digests[argv[argv.index("--tag") + 1]] = argv[-1].split("@")[1]
        return 0, ""

    def digest_of(self, image, user, password):
        return self.digests.get(image)

    def publish(self, items):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            copied = staging.publish_items(self.repo, "master", "staging", items, "owner", "u", "p", self.run_cmd,
                                           self.lookup, self.digest_of)
        return copied, out.getvalue()

    def item(self, name, tag, digest=D2, source=None):
        return {"name": name, "tag": tag, "digest": digest, "source": source or self.source(name)}

    def test_current_images_are_copied_by_digest(self):
        self.built("unbound", "1.26.3-1", self.source("unbound"))
        copied, out = self.publish([self.item("nginx", "1.30.8-1"), self.item("unbound", "1.26.3-1")])
        self.assertEqual(copied, ["ghcr.io/owner/nginx:1.30.8-1", "ghcr.io/owner/unbound:1.26.3-1"])
        self.assertEqual(self.calls, [
            ["docker", "buildx", "imagetools", "create", "--tag", "ghcr.io/owner/nginx:1.30.8-1",
             f"ghcr.io/owner/ci@{D2}"],
            ["docker", "buildx", "imagetools", "create", "--tag", "ghcr.io/owner/unbound:1.26.3-1",
             f"ghcr.io/owner/ci@{D2}"]])
        self.registry["ghcr.io/owner/nginx:1.30.8-1"] = {"digest": D2, "annotations": {"org.mailcow.source": "x"}}
        self.calls.clear()
        self.assertEqual(self.publish([self.item("nginx", "1.30.8-1")])[0], ["ghcr.io/owner/nginx:1.30.8-1"])
        self.assertEqual(self.calls, [])

    def test_images_staging_moved_on_from_are_left_out(self):
        items = [self.item("nginx", "1.30.8-1", source="0" * 64), self.item("unbound", "1.26.3-2"),
                 self.item("acme", "1.99"), self.item("olefy", "1.16", source="0" * 64)]
        copied, out = self.publish(items)
        self.assertEqual((copied, self.calls), ([], []))
        self.assertIn("nginx:1.30.8-1 left out: staging has other sources now", out)
        self.assertIn("unbound:1.26.3-2 left out: staging does not use this tag any more", out)
        self.assertIn("acme:1.99 left out: master uses this tag, it is released", out)
        self.assertIn("olefy:1.16 left out: staging does not use this tag any more", out)
        self.git("checkout", "-q", "master")
        staged, self.compose = self.compose, COMPOSE
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\n")
        self.commit(("nginx:1.30.7-1", "nginx:1.30.8-1"))
        self.compose = staged
        self.git("checkout", "-q", "staging")
        copied, out = self.publish([self.item("nginx", "1.30.8-1")])
        self.assertEqual((copied, self.calls), ([], []))
        self.assertIn("master uses this tag", out)

    def test_tags_of_new_images_from_elsewhere_are_left_out(self):
        self.write("data/Dockerfiles/olefy/Dockerfile", "FROM alpine:3.24\n")
        self.commit(extra=OLEFY)
        self.registry["ghcr.io/owner/olefy:1.16"] = {"digest": D1, "annotations": {}}
        copied, out = self.publish([self.item("olefy", "1.16")])
        self.assertEqual((copied, self.calls), ([], []))
        self.assertIn("was not built by staging", out)

    def test_failed_copies(self):
        self.digest_of = lambda image, user, password: D1
        with self.assertRaises(staging.Error):
            self.publish([self.item("nginx", "1.30.8-1")])
        self.run_cmd = lambda argv, timeout=None: (1, "denied")
        with self.assertRaises(staging.Error):
            self.publish([self.item("nginx", "1.30.8-1")])

    def test_image_list_of_the_run(self):
        good = {"name": "nginx", "tag": "1.30.8-1", "digest": D1, "amd64": D1, "source": "a" * 64}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "images.json")
            for data, ok in (([good], True), ([dict(good, source=None)], False), ([dict(good, source="A" * 64)], False),
                             ([good, good], False), ([dict(good, digest="sha256:x")], False), ({}, False)):
                with open(path, "w") as f:
                    json.dump(data, f)
                if ok:
                    self.assertEqual(staging.read_items(path), data)
                else:
                    with self.assertRaises((staging.Error, images.Error, staging.build.Error)):
                        staging.read_items(path)


class MainTest(Repo):
    def test_check_writes_the_matrix_and_fails_on_errors(self):
        base = self.git("rev-parse", "HEAD").strip()
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\n")
        head = self.commit(("nginx:1.30.7-1", "nginx:1.30.8-1"))
        with tempfile.TemporaryDirectory() as tmp:
            output, summary = os.path.join(tmp, "output"), os.path.join(tmp, "summary")
            env = {"GITHUB_OUTPUT": output, "GITHUB_STEP_SUMMARY": summary}
            with mock.patch.dict(os.environ, env), mock.patch("os.getcwd", return_value=self.repo), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(staging.main(["check", "--master", "master", "--base", base, "--head", head]), 0)
                self.write("data/Dockerfiles/acme/Dockerfile", "FROM alpine:3.24\n")
                broken = self.commit()
                self.assertEqual(staging.main(["check", "--master", "master", "--base", base, "--head", broken]), 1)
                self.assertEqual(staging.main(["check", "--master", "master", "--base", base, "--head=-p"]), 1)
            with open(output) as f:
                self.assertEqual(f.read().splitlines()[:2],
                                 ['images=[{"name": "nginx", "tag": "1.30.8-1"}]', "count=1"])
            self.assertIn("error: data/Dockerfiles/acme differs from master", err.getvalue())


if __name__ == "__main__":
    unittest.main()
