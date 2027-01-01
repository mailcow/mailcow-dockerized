import contextlib
import hashlib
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
MASTER = "refs/heads/master"
STAGING = "refs/heads/staging"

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

    def source(self, name, ref=STAGING):
        return images.image_source(self.repo, ref, name, {"nginx", "acme", "unbound", "olefy"})


class SurveyTest(Repo):
    def test_released_and_open_tags(self):
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\n")
        self.commit(("nginx:1.30.7-1", "nginx:1.30.8-1"), ("unbound:1.26.2-1", "unbound:1.26.2-2"))
        found = staging.survey(self.repo, MASTER, STAGING)
        self.assertEqual({name: (e["tag"], e["master"], e["error"]) for name, e in found.items()}, {
            "acme": ("1.99", "1.99", None), "nginx": ("1.30.8-1", "1.30.7-1", None),
            "unbound": ("1.26.2-2", "1.26.2-1", None)})
        self.assertEqual(found["nginx"]["source"], self.source("nginx"))
        self.assertNotEqual(found["nginx"]["source"], self.source("nginx", MASTER))

    def test_released_tags_keep_their_sources_and_open_tags_are_newer(self):
        self.write("data/Dockerfiles/pm/requirements.txt", "redis==7\n")
        self.commit(("nginx:1.30.7-1", "nginx:1.30.6-3"), ("unbound:1.26.2-1", "unbound:latest"))
        found = staging.survey(self.repo, MASTER, STAGING)
        self.assertIn("data/Dockerfiles/acme differs from master, which released ghcr.io/mailcow/acme:1.99",
                      found["acme"]["error"])
        self.assertEqual(found["nginx"]["error"], "ghcr.io/mailcow/nginx:1.30.6-3 has to be newer than 1.30.7-1, "
                                                  "the tag of master")
        self.assertIn("has to be newer", found["unbound"]["error"])

    def test_new_images(self):
        self.write("data/Dockerfiles/olefy/Dockerfile", "FROM alpine:3.24\n")
        self.commit(extra=OLEFY + "    watchdog-mailcow:\n      image: ghcr.io/mailcow/watchdog:2.10\n")
        found = staging.survey(self.repo, MASTER, STAGING)
        self.assertEqual((found["olefy"]["master"], found["olefy"]["error"]), (None, None))
        self.assertEqual(found["watchdog"]["error"], "ghcr.io/mailcow/watchdog has no folder data/Dockerfiles/watchdog")
        for old, tag in (("1.16", "nightly-09112026"), ("nightly-09112026", "latest"), ("latest", "2.13a")):
            self.commit((f"olefy:{old}", f"olefy:{tag}"))
            found = staging.survey(self.repo, MASTER, STAGING)
            self.assertEqual(found["olefy"]["error"], f"ghcr.io/mailcow/olefy:{tag} is no version tag such as 1.0 or "
                                                      "1.2.3-1")


class CheckTest(Repo):
    def setUp(self):
        super().setUp()
        self.registry = {}
        self.asked = []

    def lookup(self, image, user, password):
        self.asked.append((image, user, password))
        found = self.registry.get(image)
        if isinstance(found, Exception):
            raise found
        return found

    def check(self, base, head):
        return staging.check(self.repo, MASTER, base, head, "owner", self.lookup)

    def test_images_the_pull_request_changes(self):
        base = self.commit(("nginx:1.30.7-1", "nginx:1.30.6-1"))
        self.git("checkout", "-q", "-b", "feature")
        self.write("data/Dockerfiles/unbound/Dockerfile", "FROM alpine:3.24\nRUN true\n")
        self.write("data/Dockerfiles/pm/requirements.txt", "redis==7\n")
        head = self.commit(("unbound:1.26.2-1", "unbound:1.26.3-1"))
        builds, errors = self.check(base, head)
        self.assertEqual(builds, [{"name": "unbound", "tag": "1.26.3-1"}])
        self.assertEqual(len(errors), 1)
        self.assertIn("ghcr.io/mailcow/acme:1.99", errors[0])
        self.assertEqual(self.asked, [("ghcr.io/owner/unbound:1.26.3-1", None, None)])

    def test_open_tags_may_change_without_a_new_tag(self):
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\n")
        base = self.commit(("nginx:1.30.7-1", "nginx:1.30.8-1"))
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\nRUN true\n")
        head = self.commit()
        self.assertEqual(self.check(base, head), ([{"name": "nginx", "tag": "1.30.8-1"}], []))
        self.assertEqual(self.check(head, head), ([], []))

    def test_tags_from_elsewhere_are_reported(self):
        base = self.git("rev-parse", "HEAD").strip()
        head = self.commit(("unbound:1.26.2-1", "unbound:1.26.2-2"))
        for found, expected in (({"digest": D1, "annotations": {}}, (
                                    [], ["ghcr.io/owner/unbound:1.26.2-2 exists and was not built by staging, "
                                         "unbound needs another tag"])),
                                ({"digest": D1, "annotations": {"org.mailcow.source": "x"}},
                                 ([{"name": "unbound", "tag": "1.26.2-2"}], [])),
                                (images.Error("ghcr.io refused a token"), ([{"name": "unbound", "tag": "1.26.2-2"}], []))):
            self.registry["ghcr.io/owner/unbound:1.26.2-2"] = found
            self.assertEqual(self.check(base, head), expected)

    def test_refs_have_to_be_full_names(self):
        base = self.git("rev-parse", "HEAD").strip()
        for master, ref in (("master", STAGING), (MASTER, "staging"), ("origin/master", STAGING)):
            with self.assertRaises(images.Error):
                staging.survey(self.repo, master, ref)
        with self.assertRaises(images.Error):
            staging.check(self.repo, MASTER, "staging", base, "owner", self.lookup)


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
        return staging.plan(self.repo, MASTER, STAGING, "owner", refresh, "u", "p", self.lookup)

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
        self.built("unbound", "1.26.3-1", "0" * 64)
        self.assertEqual([b["name"] for b in self.plan()[0]], ["nginx", "unbound"])

    def test_tags_of_existing_images_from_elsewhere_stay(self):
        self.registry["ghcr.io/owner/unbound:1.26.3-1"] = {"digest": D1, "annotations": {}}
        builds, errors = self.plan(refresh=True)
        self.assertEqual(errors, ["ghcr.io/owner/unbound:1.26.3-1 exists and was not built by staging, "
                                  "unbound needs another tag"])
        self.assertEqual([b["name"] for b in builds], ["nginx"])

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
            copied = staging.publish_items(self.repo, MASTER, STAGING, items, "owner", "u", "p", self.run_cmd,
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

    def test_tags_from_elsewhere_are_left_out(self):
        self.write("data/Dockerfiles/olefy/Dockerfile", "FROM alpine:3.24\n")
        self.commit(extra=OLEFY)
        self.registry["ghcr.io/owner/olefy:1.16"] = {"digest": D1, "annotations": {}}
        self.registry["ghcr.io/owner/nginx:1.30.8-1"] = {"digest": D1, "annotations": {}}
        copied, out = self.publish([self.item("olefy", "1.16"), self.item("nginx", "1.30.8-1")])
        self.assertEqual((copied, self.calls), ([], []))
        self.assertIn("olefy:1.16 left out: the tag exists and was not built by staging", out)
        self.assertIn("nginx:1.30.8-1 left out: the tag exists and was not built by staging", out)

    def test_run_has_to_come_from_the_head_of_staging(self):
        older = self.git("rev-parse", "HEAD").strip()
        on_staging = self.commit()
        self.assertIsNone(staging.check_run(self.repo, STAGING, on_staging, staging.WORKFLOW))
        self.assertIsNone(staging.check_run(self.repo, STAGING, on_staging, staging.WORKFLOW + "@refs/heads/staging"))
        self.assertEqual(staging.check_run(self.repo, STAGING, older, staging.WORKFLOW),
                         f"staging moved on to {on_staging[:12]}, the run of that commit publishes")
        self.git("checkout", "-q", "-b", "other")
        elsewhere = self.commit(("nginx:1.30.8-1", "nginx:1.30.8-2"))
        for sha, path, text in ((elsewhere, staging.WORKFLOW, "is no commit of staging"),
                                (older, ".github/workflows/other.yml", "not from"),
                                (on_staging, ".github/workflows/other.yml", "not from"),
                                (on_staging, ".github/workflows/staging_images.yml.yml", "not from"),
                                (on_staging, None, "not from"),
                                ("f" * 40, staging.WORKFLOW, "git merge-base failed")):
            with self.assertRaises(staging.Error) as caught:
                staging.check_run(self.repo, STAGING, sha, path)
            self.assertIn(text, str(caught.exception))
        for sha, ref in ((on_staging[:12], STAGING), (on_staging, "staging"), ("-p" + "0" * 38, STAGING)):
            with self.assertRaises(images.Error):
                staging.check_run(self.repo, ref, sha, staging.WORKFLOW)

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
                digest = write_list(path, data)
                if ok:
                    self.assertEqual(staging.read_items(path, digest), data)
                    with self.assertRaisesRegex(images.Error, "is not the file with"):
                        staging.read_items(path, D1)
                else:
                    with self.assertRaises((staging.Error, images.Error, staging.build.Error)):
                        staging.read_items(path, digest)


def write_list(path, data):
    text = json.dumps(data).encode()
    with open(path, "wb") as f:
        f.write(text)
    return "sha256:" + hashlib.sha256(text).hexdigest()


class MainTest(Repo):
    def test_publish_takes_the_sealed_list_of_the_head(self):
        older = self.git("rev-parse", "HEAD").strip()
        head = self.commit()
        item = {"name": "nginx", "tag": "1.30.8-1", "digest": D1, "amd64": D1, "source": "a" * 64}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "images.json")
            digest = write_list(path, [item])
            env = {"GITHUB_REPOSITORY": "mailcow/mailcow-dockerized", "GH_TOKEN": "token"}

            def publish(sha, run_id="21052584327", seal=(digest, None)):
                argv = ["publish", "--master", MASTER, "--staging", STAGING, "--run-id", run_id, "--run-sha", sha,
                        "--run-path", staging.WORKFLOW, "--images", path]
                with mock.patch.dict(os.environ, env), mock.patch("os.getcwd", return_value=self.repo), \
                        mock.patch.object(staging.publish, "sealed_list", return_value=seal) as sealed, \
                        mock.patch.object(staging, "publish_items", return_value=["ghcr.io/mailcow/nginx:1.30.8-1"]) \
                        as copy, contextlib.redirect_stdout(io.StringIO()) as out, \
                        contextlib.redirect_stderr(io.StringIO()) as err:
                    code = staging.main(argv)
                return code, sealed, copy, out.getvalue() + err.getvalue()

            code, sealed, copy, out = publish(head)
            self.assertEqual(code, 0, out)
            self.assertEqual(sealed.call_args.args[1], "21052584327")
            self.assertEqual(copy.call_args.args[3], [item])
            self.assertIn("Published: ghcr.io/mailcow/nginx:1.30.8-1", out)
            code, sealed, copy, out = publish(older)
            self.assertEqual((code, sealed.called, copy.called), (0, False, False))
            self.assertIn(f"Nothing published: staging moved on to {head[:12]}", out)
            for args, text in (((head, "77", (None, "the run has no tested image list")), "no tested image list"),
                               ((head, "77", (D2, None)), "is not the file with"),
                               ((head, "7 7"), "invalid run id"), ((head, "1" * 21), "invalid run id")):
                code, sealed, copy, out = publish(*args)
                self.assertEqual((code, copy.called), (1, False), out)
                self.assertIn(text, out)

    def test_check_writes_the_matrix_and_fails_on_errors(self):
        base = self.git("rev-parse", "HEAD").strip()
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\n")
        head = self.commit(("nginx:1.30.7-1", "nginx:1.30.8-1"))
        with tempfile.TemporaryDirectory() as tmp:
            output, summary = os.path.join(tmp, "output"), os.path.join(tmp, "summary")
            env = {"GITHUB_OUTPUT": output, "GITHUB_STEP_SUMMARY": summary, "GITHUB_REPOSITORY": "mailcow/mailcow-dockerized"}
            with mock.patch.dict(os.environ, env), mock.patch("os.getcwd", return_value=self.repo), \
                    mock.patch.object(staging.images, "registry_annotations", return_value=None) as lookup, \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
                self.assertEqual(staging.main(["check", "--master", MASTER, "--base", base, "--head", head]), 0)
                lookup.assert_called_once_with("ghcr.io/mailcow/nginx:1.30.8-1", None, None)
                self.write("data/Dockerfiles/acme/Dockerfile", "FROM alpine:3.24\n")
                broken = self.commit()
                self.assertEqual(staging.main(["check", "--master", MASTER, "--base", base, "--head", broken]), 1)
                self.assertEqual(staging.main(["check", "--master", MASTER, "--base", base, "--head=-p"]), 1)
            with open(output) as f:
                self.assertEqual(f.read().splitlines()[:2],
                                 ['images=[{"name": "nginx", "tag": "1.30.8-1"}]', "count=1"])
            self.assertIn("error: data/Dockerfiles/acme differs from master", err.getvalue())


if __name__ == "__main__":
    unittest.main()
