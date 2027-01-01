import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "helper-scripts", "ci"))
import images  # noqa: E402

COMPOSE = """\
x-db-version: &db_version DB_VERSION=02112026_1600

services:

    unbound-mailcow:
      image: ghcr.io/mailcow/unbound:1.26.2-1

    mysql-mailcow:
      image: mariadb:10.11

    nginx-mailcow:
      image: ghcr.io/mailcow/nginx:1.30.7-1
#      image: ghcr.io/mailcow/nginx:0.1

    acme-mailcow:
      image: ghcr.io/mailcow/acme:1.99
"""


class ComposeTest(unittest.TestCase):
    def test_lists_only_mailcow_images(self):
        self.assertEqual(
            images.compose_images(COMPOSE),
            {"unbound": "1.26.2-1", "nginx": "1.30.7-1", "acme": "1.99"},
        )

    def test_rejects_two_tags_for_one_image(self):
        text = COMPOSE + "    other:\n      image: ghcr.io/mailcow/nginx:1.30.8-1\n"
        with self.assertRaises(images.Error):
            images.compose_images(text)

    def test_rejects_unexpected_characters(self):
        for line in ("      image: ghcr.io/mailcow/nginx:1.30.7-1;id", "      image: ghcr.io/mailcow/Nginx:1"):
            with self.assertRaises(images.Error):
                images.compose_images(line + "\n")

    def test_rejects_image_lines_it_cannot_read(self):
        for line in (
            "      image: ghcr.io/mailcow/nginx:1.30.7-1  # pinned",
            "      image: \"ghcr.io/mailcow/nginx:1.30.7-1\"",
            "      image: 'ghcr.io/mailcow/nginx:1.30.7-1'",
        ):
            with self.assertRaises(images.Error):
                images.compose_images(line + "\n")
        self.assertEqual(images.compose_images("      image: mariadb:10.11  # other image\n"), {})

    def test_other_owners_on_ghcr_io_are_no_silent_others(self):
        for line in ("      image: ghcr.io/mailcow-x/nginx:1.30.7-1", "      image: ghcr.io/other/nginx:1",
                     "      image: GHCR.io/mailcow/nginx:1.30.7-1"):
            with self.assertRaises(images.Error):
                images.compose_images(line + "\n")

    def test_ghcr_io_only_in_image_lines(self):
        for text in ("x-ci: &ci ghcr.io/mailcow/ci@sha256:" + "a" * 64 + "\nservices:\n  a:\n    image: *ci\n",
                     "services:\n  a:\n    image: >-\n      ghcr.io/mailcow/ci:x\n",
                     "services:\n  a:\n    image: ghcr.io/mailcow/nginx:1.30.7-1\n    restart: always  # GHCR.IO\n"):
            with self.assertRaisesRegex(images.Error, "unexpected line with ghcr.io"):
                images.compose_images(text)
        self.assertEqual(images.compose_images("  # image: ghcr.io/mailcow/ci:x\n"), {})

    def test_set_tag_command_keeps_the_file_on_errors(self):
        with tempfile.TemporaryDirectory() as tmp, contextlib.chdir(tmp):
            with open(images.COMPOSE, "w", encoding="utf-8") as f:
                f.write(COMPOSE)
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(images.main(["set-tag", "--name", "sogo", "--tag", "5.12.14-1"]), 1)
                self.assertEqual(images.main(["set-tag", "--name", "nginx", "--tag", "1.30.8-1;x"]), 1)
            with open(images.COMPOSE, encoding="utf-8") as f:
                self.assertEqual(f.read(), COMPOSE)
            self.assertEqual(images.main(["set-tag", "--name", "nginx", "--tag", "1.30.8-1"]), 0)
            with open(images.COMPOSE, encoding="utf-8") as f:
                self.assertEqual(f.read(), COMPOSE.replace("1.30.7-1", "1.30.8-1"))

    def test_set_tag_changes_exactly_one_line(self):
        text = images.set_tag(COMPOSE.replace("\n", "\r\n"), "nginx", "1.30.8-1")
        self.assertIn("      image: ghcr.io/mailcow/nginx:1.30.8-1\r\n", text)
        self.assertIn("#      image: ghcr.io/mailcow/nginx:0.1\r\n", text)
        self.assertEqual(text.replace("1.30.8-1", "1.30.7-1"), COMPOSE.replace("\n", "\r\n"))

    def test_set_tag_needs_the_image_once(self):
        with self.assertRaises(images.Error):
            images.set_tag(COMPOSE, "sogo", "5.12.14-1")
        with self.assertRaises(images.Error):
            images.set_tag(COMPOSE, "nginx", "1.30.8-1\n      image: evil")


class TagTest(unittest.TestCase):
    def test_component_with_same_version_gets_next_revision(self):
        self.assertEqual(images.next_tag("nginx", "1.30.7-1", "1.30.7"), "1.30.7-2")
        self.assertEqual(images.next_tag("dovecot", "2.3.21.1-5", "2.3.21.1"), "2.3.21.1-6")

    def test_component_with_new_version_starts_at_revision_one(self):
        self.assertEqual(images.next_tag("postfix", "3.10.13-4", "3.10.14"), "3.10.14-1")

    def test_component_without_revision_gets_one(self):
        self.assertEqual(images.next_tag("postfix-tlspol", "1.14.5", "1.14.5"), "1.14.5-1")

    def test_component_needs_a_valid_version(self):
        with self.assertRaises(images.Error):
            images.next_tag("nginx", "1.30.7-1")
        with self.assertRaises(images.Error):
            images.next_tag("nginx", "1.30.7-1", "1.30.7 -1")

    def test_own_images_count_their_version(self):
        self.assertEqual(images.next_tag("netfilter", "1.67"), "1.68")
        self.assertEqual(images.next_tag("acme", "1.99"), "2.00")
        self.assertEqual(images.next_tag("acme", "1.9"), "2.0")

    def test_unknown_tag_format(self):
        with self.assertRaises(images.Error):
            images.next_tag("watchdog", "latest")

    def test_check_tag(self):
        images.check_tag("nginx", "1.30.7-2", "1.30.7")
        images.check_tag("postfix-tlspol", "1.14.5", "1.14.5")
        images.check_tag("acme", "2.00", "anything")
        with self.assertRaises(images.Error):
            images.check_tag("postfix", "3.10.13-2", "3.10.14")

    def test_order_of_tags(self):
        ordered = ["1.14.5", "1.14.5-1", "1.14.5-2", "1.14.6-1", "1.14.10-1", "1.15.0-1"]
        for older, newer in zip(ordered, ordered[1:]):
            self.assertTrue(images.newer_tag(newer, older), (newer, older))
            self.assertFalse(images.newer_tag(older, newer), (older, newer))
        self.assertTrue(images.newer_tag("2.00", "1.99"))
        self.assertTrue(images.newer_tag("1.10", "1.9"))
        self.assertFalse(images.newer_tag("1.99", "1.99"))
        for other in ("latest", "nightly-09112026", "1.30.7-alpine", ""):
            self.assertIsNone(images.tag_key(other))
            self.assertFalse(images.newer_tag(other, "1.99"))
            self.assertFalse(images.newer_tag("1.99", other))
        self.assertEqual(images.version_key("1.26.10"), (1, 26, 10))
        self.assertIsNone(images.version_key(None))

    def test_versions_have_bounded_numbers(self):
        self.assertEqual(images.version_key("2.3.21.1"), (2, 3, 21, 1))
        self.assertEqual(images.version_key("999999999.1.2.3.4.5"), (999999999, 1, 2, 3, 4, 5))
        for version in ("1" * 5000 + ".1", "1234567890.1", "1.2.3.4.5.6.7", "1", "\u0661.\u0662", "1.2\n"):
            self.assertIsNone(images.version_key(version), version)
            with self.assertRaises(images.Error):
                images.next_tag("nginx", "1.30.7-1", version)

    def test_next_release(self):
        self.assertEqual(images.next_release("2026-11b"), "2026-11c")
        self.assertEqual(images.next_release("2026-12"), "2026-12a")
        for latest in ("2026-11z", "v2026-11", "2026-11b\n", "", None):
            with self.assertRaises(images.Error):
                images.next_release(latest)


class VersionTest(unittest.TestCase):
    OUTPUTS = {
        "clamd": "ClamAV 1.4.7\n",
        "dovecot": "2.3.21.1 (d492236fa0)\n",
        "nginx": "nginx version: nginx/1.30.7\n",
        "phpfpm": "8.5.13",
        "postfix": "3.10.13\n/usr/sbin/postconf: warning: open /opt/postfix/conf/master.cf: No such file or directory\n",
        "postfix-tlspol": "postfix-tlspol v1.14.5\n",
        "rspamd": "Rspamd daemon version 4.2.3\n\n",
        "unbound": "Version 1.26.2\n\nConfigure line: --prefix=/usr\n",
    }

    def test_reads_version_from_the_image(self):
        expected = {"clamd": "1.4.7", "dovecot": "2.3.21.1", "nginx": "1.30.7", "phpfpm": "8.5.13",
                    "postfix": "3.10.13", "postfix-tlspol": "1.14.5", "rspamd": "4.2.3", "unbound": "1.26.2"}
        for name, output in self.OUTPUTS.items():
            with mock.patch.object(images, "run", return_value=(0, output)) as run:
                self.assertEqual(images.image_version(name, "ghcr.io/mailcow/ci:x"), expected[name])
                argv = run.call_args[0][0]
                self.assertEqual(argv[:7], ["docker", "run", "--rm", "--network", "none", "--entrypoint",
                                            images.COMPONENT_VERSIONS[name]["run"][0]])
                self.assertEqual(argv[7], "ghcr.io/mailcow/ci:x")

    def test_sogo_version_comes_from_the_dockerfile(self):
        dockerfile = "FROM debian:bookworm\nARG SOGO_VERSION=SOGo-5.12.13\nARG GOSU_VERSION=1.20\n"
        self.assertEqual(images.image_version("sogo", "ghcr.io/mailcow/ci:x", dockerfile), "5.12.13")

    def test_failures(self):
        with mock.patch.object(images, "run", return_value=(1, "exec failed")):
            with self.assertRaises(images.Error):
                images.image_version("nginx", "ghcr.io/mailcow/ci:x")
        with mock.patch.object(images, "run", return_value=(0, "nginx version: unknown")):
            with self.assertRaises(images.Error):
                images.image_version("nginx", "ghcr.io/mailcow/ci:x")
        with self.assertRaises(images.Error):
            images.image_version("acme", "ghcr.io/mailcow/ci:x")
        for image in ("--privileged", "ghcr.io/mailcow/ci:x --privileged", "docker.io/library/nginx:1"):
            with self.assertRaises(images.Error):
                images.image_version("nginx", image)

    def test_check_version_command(self):
        def check(name, tag):
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return images.main(["check-version", "--name", name, "--image", "ghcr.io/mailcow/ci:x", "--tag", tag])

        with mock.patch.object(images, "run", return_value=(0, "nginx version: nginx/1.30.7\n")):
            self.assertEqual(check("nginx", "1.30.7-2"), 0)
            self.assertEqual(check("nginx", "1.30.8-1"), 1)
        with mock.patch.object(images, "run") as run:
            self.assertEqual(check("acme", "2.00"), 0)
            run.assert_not_called()


class SealedTest(unittest.TestCase):
    def test_file_has_to_match_its_digest(self):
        data = b'[{"name": "nginx"}]\n'
        with tempfile.NamedTemporaryFile("wb", suffix=".json", delete=False) as f:
            f.write(data)
        self.addCleanup(os.unlink, f.name)
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        self.assertEqual(images.read_sealed(f.name, digest), [{"name": "nginx"}])
        for other in ("sha256:" + "0" * 64, digest.upper(), digest[7:], "", None):
            with self.assertRaises(images.Error):
                images.read_sealed(f.name, other)


class FakeResponse(io.BytesIO):
    def __init__(self, body=b"", headers=None):
        super().__init__(body)
        self.headers = headers or {}


def http_error(code):
    return urllib.error.HTTPError("https://ghcr.io", code, "error", {}, io.BytesIO())


class RegistryTest(unittest.TestCase):
    DIGEST = "sha256:" + "a" * 64

    def opener(self, manifest):
        calls = []

        def opener(request, timeout):
            calls.append(request)
            if "/token?" in request.full_url:
                return FakeResponse(json.dumps({"token": "t"}).encode())
            if isinstance(manifest, Exception):
                raise manifest
            return FakeResponse(headers={"Docker-Content-Digest": manifest})
        return opener, calls

    def test_existing_tag(self):
        opener, calls = self.opener(self.DIGEST)
        self.assertEqual(images.registry_digest("ghcr.io/mailcow/nginx:1.30.7-1", opener=opener), self.DIGEST)
        self.assertIn("scope=repository%3Amailcow%2Fnginx%3Apull", calls[0].full_url)
        self.assertEqual(calls[1].full_url, "https://ghcr.io/v2/mailcow/nginx/manifests/1.30.7-1")
        self.assertEqual(calls[1].get_method(), "HEAD")

    def test_credentials_are_sent_to_the_token_endpoint_only(self):
        opener, calls = self.opener(self.DIGEST)
        images.registry_digest("ghcr.io/mailcow/nginx:1.30.7-1", "user", "secret", opener=opener)
        self.assertTrue(calls[0].get_header("Authorization").startswith("Basic "))
        self.assertEqual(calls[1].get_header("Authorization"), "Bearer t")
        for request in calls:
            moved = urllib.request.HTTPRedirectHandler().redirect_request(
                request, None, 302, "Found", {}, "https://elsewhere.example/x")
            self.assertIsNone(moved.get_header("Authorization"))

    def test_missing_tag(self):
        opener, _ = self.opener(http_error(404))
        self.assertIsNone(images.registry_digest("ghcr.io/mailcow/nginx:0.0-1", opener=opener))

    def test_other_answers_fail(self):
        for manifest in (http_error(401), http_error(500), "sha256:short", None):
            opener, _ = self.opener(manifest)
            with self.assertRaises(images.Error):
                images.registry_digest("ghcr.io/mailcow/nginx:1.30.7-1", opener=opener)

    def test_needs_a_tag(self):
        for image in ("ghcr.io/mailcow/nginx", "ghcr.io/mailcow/nginx@" + DIGEST_A, "ghcr.io/mailcow/nginx:1?x=1"):
            with self.assertRaises(images.Error):
                images.registry_digest(image, opener=None)

    def index_opener(self, body, digest=None, error=None):
        calls = []

        def opener(request, timeout):
            calls.append(request)
            if "/token?" in request.full_url:
                return FakeResponse(json.dumps({"token": "t"}).encode())
            if error:
                raise error
            return FakeResponse(body, {"Docker-Content-Digest": digest or "sha256:" + hashlib.sha256(body).hexdigest()})
        return opener, calls

    def test_annotations_of_a_manifest_list(self):
        body = json.dumps({"mediaType": "application/vnd.oci.image.index.v1+json", "manifests": [],
                           "annotations": {"org.mailcow.source": "a" * 64, "n": 1}}).encode()
        opener, calls = self.index_opener(body)
        digest = "sha256:" + hashlib.sha256(body).hexdigest()
        self.assertEqual(images.registry_annotations("ghcr.io/mailcow/nginx:1.30.9-1", opener=opener),
                         {"digest": digest, "annotations": {"org.mailcow.source": "a" * 64}})
        self.assertEqual(calls[1].get_method(), "GET")
        opener, _ = self.index_opener(json.dumps({"manifests": []}).encode())
        found = images.registry_annotations("ghcr.io/mailcow/nginx:1.30.9-1", opener=opener)
        self.assertEqual(found["annotations"], {})
        opener, _ = self.index_opener(b"", error=http_error(404))
        self.assertIsNone(images.registry_annotations("ghcr.io/mailcow/nginx:1.30.9-1", opener=opener))

    def test_manifest_has_to_match_its_digest(self):
        for body, digest in ((b'{"annotations": {}}', DIGEST_A), (b"[]", None), (b"x", None),
                             (b'{"annotations": []}', None), (b" " * (images.MAX_MANIFEST + 1), None)):
            opener, _ = self.index_opener(body, digest)
            with self.assertRaises(images.Error):
                images.registry_annotations("ghcr.io/mailcow/nginx:1.30.9-1", opener=opener)

    def test_manifest_keys_are_read_as_go_reads_them(self):
        good = '{"manifests": [{"digest": "%s", "platform": {"os": "linux"}}], "annotations": {}}' % DIGEST_A
        for body in (good.replace('"annotations"', '"Manifests": [], "annotations"'),
                     good.replace('"annotations"', '"manife\u017fts": [], "annotations"'),
                     good.replace('"annotations"', '"MANIFESTS": [], "annotations"'),
                     good.replace('"os"', '"OS": "windows", "os"'),
                     good.replace('"platform"', '"Digest": "%s", "platform"' % DIGEST_A),
                     good.replace('"annotations"', '"manifests": [], "annotations"')):
            opener, _ = self.index_opener(body.encode())
            with self.assertRaisesRegex(images.Error, "no valid JSON: duplicate key"):
                images.registry_manifest("ghcr.io/mailcow/ci:nginx-x", opener=opener, method="GET")
        for body in (good.encode("utf-16"), b"\xef\xbb\xbf" + good.encode(), good.encode().replace(b"linux", b"l\xffx")):
            opener, _ = self.index_opener(body)
            with self.assertRaisesRegex(images.Error, "no valid JSON"):
                images.registry_manifest("ghcr.io/mailcow/ci:nginx-x", opener=opener, method="GET")
        opener, _ = self.index_opener(good.encode())
        self.assertEqual(images.registry_manifest("ghcr.io/mailcow/ci:nginx-x", opener=opener, method="GET")[1],
                         json.loads(good))


DIGEST_A = "sha256:" + "a" * 64


class DetectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = self.tmp.name
        self.git("init", "-q", "-b", "master")
        self.git("config", "user.email", "ci@example.org")
        self.git("config", "user.name", "ci")
        self.write("docker-compose.yml", COMPOSE)
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.7-alpine\n")
        self.write("data/Dockerfiles/acme/Dockerfile", "FROM alpine:3.24\nCOPY --from=pm requirements.txt /tmp/\n")
        self.write("data/Dockerfiles/unbound/Dockerfile", "FROM alpine:3.24\n")
        self.write("data/Dockerfiles/pm/requirements.txt", "redis\n")
        self.write("data/Dockerfiles/backup/Dockerfile", "FROM debian:trixie-slim\n")
        self.commit()
        self.base = self.git("rev-parse", "HEAD").strip()

    def tearDown(self):
        self.tmp.cleanup()

    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        return subprocess.run(["git", "-C", self.repo, *args], check=True, capture_output=True, text=True, env=env).stdout

    def write(self, path, text):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD").strip()

    def detect(self):
        return images.detect(self.repo, self.base, self.commit())

    def test_later_changes_on_the_base_do_not_count(self):
        self.git("checkout", "-q", "-b", "maint/unbound")
        self.write("docker-compose.yml", COMPOSE.replace("unbound:1.26.2-1", "unbound:1.26.2-2"))
        head = self.commit()
        self.git("checkout", "-q", "master")
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\n")
        self.write("docker-compose.yml", COMPOSE.replace("nginx:1.30.7-1", "nginx:1.30.8-1"))
        master = self.commit()
        self.assertEqual(images.detect(self.repo, master, head),
                         ([{"name": "unbound", "old": "1.26.2-1", "tag": "1.26.2-2"}], []))

    def test_changed_folder_needs_a_new_tag(self):
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\n")
        builds, errors = self.detect()
        self.assertEqual(builds, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("data/Dockerfiles/nginx", errors[0])

    def test_changed_folder_with_new_tag_is_built(self):
        self.write("data/Dockerfiles/nginx/Dockerfile", "FROM nginx:1.30.8-alpine\n")
        self.write("docker-compose.yml", COMPOSE.replace("nginx:1.30.7-1", "nginx:1.30.8-1"))
        builds, errors = self.detect()
        self.assertEqual(errors, [])
        self.assertEqual(builds, [{"name": "nginx", "old": "1.30.7-1", "tag": "1.30.8-1"}])

    def test_new_tag_alone_is_a_rebuild(self):
        self.write("docker-compose.yml", COMPOSE.replace("unbound:1.26.2-1", "unbound:1.26.2-2"))
        builds, errors = self.detect()
        self.assertEqual((builds, errors), ([{"name": "unbound", "old": "1.26.2-1", "tag": "1.26.2-2"}], []))

    def test_shared_build_context_needs_new_tags_of_its_users(self):
        self.write("data/Dockerfiles/pm/requirements.txt", "redis==7\n")
        builds, errors = self.detect()
        self.assertEqual(builds, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("data/Dockerfiles/acme", errors[0])

    def test_moving_a_file_out_of_a_folder_counts_as_change(self):
        self.write("data/Dockerfiles/nginx/extra.conf", "x\n")
        self.base = self.commit()
        self.git("mv", "data/Dockerfiles/nginx/extra.conf", "data/extra.conf")
        builds, errors = self.detect()
        self.assertEqual(len(errors), 1)

    def test_file_names_with_special_characters(self):
        self.write("data/Dockerfiles/nginx/\u00e4 \"x\".conf", "x\n")
        builds, errors = self.detect()
        self.assertEqual(len(errors), 1)

    def test_ignored_folders_and_other_files(self):
        self.write("data/Dockerfiles/backup/Dockerfile", "FROM debian:trixie\n")
        self.write("data/conf/nginx/site.conf", "x\n")
        self.assertEqual(self.detect(), ([], []))

    def test_new_image_is_built(self):
        self.write("docker-compose.yml", COMPOSE + "    olefy-mailcow:\n      image: ghcr.io/mailcow/olefy:1.16\n")
        builds, errors = self.detect()
        self.assertEqual((builds, errors), ([{"name": "olefy", "old": None, "tag": "1.16"}], []))

    def test_refs_are_checked(self):
        for base, head in (("--output=/tmp/x", "HEAD"), ("HEAD", "-p"), ("HEAD~1", "HEAD"), ("master", "HEAD")):
            with self.assertRaises(images.Error):
                images.detect(self.repo, base, head)

    def test_only_full_refs_and_commits(self):
        for ref in ("HEAD", self.base, "refs/heads/master", "refs/remotes/origin/staging"):
            self.assertTrue(images.REF_RE.fullmatch(ref), ref)
        for ref in ("master", "origin/master", "refs/tags/x", "refs/heads/a..b", "refs/heads/", "HEAD~1", "-p",
                    self.base[:12], self.base.upper()):
            self.assertIsNone(images.REF_RE.fullmatch(ref), ref)

    def test_a_tag_named_like_the_remote_branch_does_not_count(self):
        self.git("checkout", "-q", "-b", "maint/unbound")
        self.write("docker-compose.yml", COMPOSE.replace("unbound:1.26.2-1", "unbound:1.26.2-2"))
        head = self.commit()
        self.git("update-ref", "refs/remotes/origin/master", self.base)
        self.git("tag", "origin/master", head)
        self.assertEqual(images.git(self.repo, "rev-parse", "origin/master"), head + "\n")
        self.assertEqual(images.detect(self.repo, "refs/remotes/origin/master", head),
                         ([{"name": "unbound", "old": "1.26.2-1", "tag": "1.26.2-2"}], []))


class SourceTest(DetectTest):
    NAMES = {"nginx", "acme", "unbound"}

    def source(self, name, ref="HEAD"):
        return images.image_source(self.repo, ref, name, self.NAMES)

    def test_trees_of_the_folders(self):
        trees = images.dockerfile_trees(self.repo, "HEAD")
        self.assertEqual(sorted(trees), ["acme", "backup", "nginx", "pm", "unbound"])
        self.assertEqual(trees["pm"], self.git("rev-parse", "HEAD:data/Dockerfiles/pm").strip())

    def test_source_follows_the_folder_and_the_shared_contexts(self):
        before = {name: self.source(name) for name in self.NAMES}
        self.assertTrue(all(images.SOURCE_RE.fullmatch(source) for source in before.values()))
        self.write("data/Dockerfiles/pm/requirements.txt", "redis==7\n")
        self.write("data/Dockerfiles/backup/Dockerfile", "FROM debian:trixie\n")
        self.write("data/conf/nginx/site.conf", "x\n")
        self.commit()
        self.assertEqual({name: self.source(name) == before[name] for name in self.NAMES},
                         {"acme": False, "nginx": True, "unbound": True})
        self.write("data/Dockerfiles/nginx/extra.conf", "x\n")
        self.commit()
        self.assertNotEqual(self.source("nginx"), before["nginx"])
        self.assertEqual(self.source("unbound", self.base), before["unbound"])

    def test_missing_folder_and_refs(self):
        with self.assertRaises(images.Error):
            images.image_source(self.repo, "HEAD", "olefy", self.NAMES)
        for ref in ("--output=/tmp/x", "HEAD~1"):
            with self.assertRaises(images.Error):
                images.dockerfile_trees(self.repo, ref)

    def test_shared_contexts(self):
        dockerfile = "FROM alpine\nCOPY --from=pm a /a\nCOPY --from=nginx b /b\nCOPY --from=backup c /c\n"
        self.assertEqual(images.shared_contexts(dockerfile, ["pm", "nginx", "backup", "pmx", "Bad"], {"nginx"}), ["pm"])


if __name__ == "__main__":
    unittest.main()
