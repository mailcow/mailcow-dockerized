import base64
import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
import urllib.request
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "helper-scripts", "ci"))
import images  # noqa: E402
import publish  # noqa: E402
import updates  # noqa: E402
from test_publish import BOT_LOGIN, REPO, FakeGitHub, ci_run, review  # noqa: E402

MASTER = "1" * 40
HEAD = "2" * 40
PARENT = "9" * 40
TARGET_HEAD = "8" * 40
D1, D2, D3 = ("sha256:" + c * 64 for c in "abc")
NOW = 1_800_000_000
HOUR = updates.HOUR

COMPOSE = """services:
    unbound-mailcow:
      image: ghcr.io/mailcow/unbound:1.26.2-1
    mysql-mailcow:
      image: mariadb:10.11.20
    redis-mailcow:
      image: redis:7.4.12-alpine
    clamd-mailcow:
      image: ghcr.io/mailcow/clamd:1.4.7-1
    rspamd-mailcow:
      image: ghcr.io/mailcow/rspamd:4.2.3-2
    sogo-mailcow:
      image: ghcr.io/mailcow/sogo:5.12.13-1
    postfix-tlspol-mailcow:
      image: ghcr.io/mailcow/postfix-tlspol:1.14.5
    nginx-mailcow:
      image: ghcr.io/mailcow/nginx:1.30.7-1
    acme-mailcow:
      image: ghcr.io/mailcow/acme:1.99
    ofelia-mailcow:
      image: mcuadros/ofelia:0.3.23
"""

DOCKERFILES = {
    "acme": "FROM alpine:3.24\nCOPY --from=pm requirements.txt /tmp/\n",
    "clamd": "FROM alpine:3.24 AS builder\nENV CLAMD_VERSION=1.4.7\nFROM alpine:3.24\n"
             "COPY --from=builder /usr/local /usr/local\n",
    "nginx": "FROM nginx:1.30.7-alpine\nRUN apk upgrade --no-cache\n",
    "postfix-tlspol": "FROM golang:1.26-trixie AS builder\nENV GOTOOLCHAIN=local \\\n    VERSION=1.14.5\n"
                      "FROM debian:trixie-slim\n",
    "rspamd": "FROM debian:trixie-slim\nARG RSPAMD_VER=rspamd_4.2.3-1~50bde75\nARG CODENAME=trixie\n",
    "sogo": "# Version: SOGo-5.12.13\nFROM debian:bookworm\nARG SOGO_VERSION=SOGo-5.12.13\nARG SOPE_VERSION=SOPE-5.12.13\n"
            "RUN echo SOGo-5.12.130\n",
    "unbound": "FROM alpine:3.24\n",
}


def files():
    result = {"docker-compose.yml": COMPOSE}
    result.update({updates.dockerfile(name): text for name, text in DOCKERFILES.items()})
    return result


def probe_entry(**changes):
    entry = {"time": NOW - HOUR, "published": D1, "bases": {"alpine:3.24": D2}, "published_fixable": [],
             "version": None, "fixable": {}}
    entry.update(changes)
    return entry


def scan_entry(fixable, digest=D1):
    return {"digest": digest, "db": "db", "fixable": fixable}


def bot_pull(body="", labels=(), draft=False):
    return {"number": 7, "draft": draft, "title": updates.TITLE, "body": body, "base": {"ref": "master"},
            "labels": [{"name": name} for name in labels],
            "head": {"sha": HEAD, "ref": updates.BRANCH, "repo": {"full_name": REPO}}}


def staging_pull(labels=()):
    return {"number": 9, "draft": False, "title": updates.STAGING_TITLE, "body": "", "base": {"ref": "staging"},
            "labels": [{"name": name} for name in labels],
            "head": {"sha": TARGET_HEAD, "ref": updates.STAGING_BRANCH, "repo": {"full_name": REPO}}}


def pushed(gh, branch=updates.BRANCH, sha=HEAD, login=BOT_LOGIN):
    """The last push to branch on GitHub."""
    query = urllib.parse.urlencode({"ref": f"refs/heads/{branch}", "direction": "desc", "per_page": 1})
    gh.add("GET", f"/activity?{query}", [{"activity_type": "force_push", "after": sha, "actor": {"login": login}}])


def content(text):
    return {"encoding": "base64", "content": base64.b64encode(text.encode()).decode()}


class Response(io.BytesIO):
    def __init__(self, body=b"", headers=None):
        super().__init__(body)
        self.headers = headers or {}


class Repo:
    """Checkout with docker-compose.yml and Dockerfiles, git without the global configuration."""

    def __init__(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        for path, text in files().items():
            self.write(path, text)
        self.write("data/Dockerfiles/pm/requirements.txt", "redis\n")
        self.git("init", "-q", "-b", "master")
        self.git("config", "user.email", "ci@example.org")
        self.git("config", "user.name", "ci")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")
        self.head = self.git("rev-parse", "HEAD").strip()

    def write(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)

    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        return subprocess.run(["git", "-C", self.root, *args], check=True, capture_output=True, text=True,
                              env=env).stdout

    def cleanup(self):
        self.tmp.cleanup()


class SourcesTest(unittest.TestCase):
    FIRST = updates.HUB_API + "namespaces/library/repositories/nginx/tags?page_size=100&name=1.30."

    def setUp(self):
        self.state = updates.new_state()
        self.pages = {}
        self.warnings = []

    def get(self, url):
        if url not in self.pages:
            raise updates.Error("example.org answered HTTP 503")
        page = self.pages[url]
        return page if isinstance(page, str) else json.dumps(page)

    def sources(self, gh=None, offline=False):
        return updates.Sources(self.state, gh, self.get, self.warnings.append, offline)

    def test_docker_hub_pages_and_the_prefix(self):
        second = updates.HUB_API + "namespaces/library/repositories/nginx/tags?page=2"
        self.pages[self.FIRST] = {"results": [{"name": "1.30.8-alpine"}, {"name": "stable-1.30.8"}], "next": second}
        self.pages[second] = {"results": [{"name": "1.30.9-alpine"}, {"name": "1.30.9 alpine"}, "x"], "next": None}
        self.assertEqual(self.sources().hub("library/nginx", "1.30."), ["1.30.8-alpine", "1.30.9-alpine"])
        self.assertEqual(self.state["lookups"]["hub library/nginx 1.30."], ["1.30.8-alpine", "1.30.9-alpine"])
        self.assertEqual(self.warnings, [])

    def test_failed_lookup_keeps_the_last_answer(self):
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.7-alpine"]
        self.assertEqual(self.sources().hub("library/nginx", "1.30."), ["1.30.7-alpine"])
        self.pages[self.FIRST] = {"results": [{"name": "1.30.8-alpine"}], "next": "https://example.org/v2/x"}
        self.assertEqual(self.sources().hub("library/nginx", "1.30."), ["1.30.7-alpine"])
        self.pages[self.FIRST] = "<html>"
        self.assertEqual(self.sources().hub("library/nginx", "1.30."), ["1.30.7-alpine"])
        self.assertEqual(len(self.warnings), 3)
        self.assertIn("unexpected link", self.warnings[1])

    def test_offline_uses_saved_answers_only(self):
        self.state["lookups"]["rspamd trixie"] = ["rspamd_4.2.4-1~abc~trixie_amd64.deb"]
        self.assertEqual(self.sources(offline=True).rspamd("trixie"), ["rspamd_4.2.4-1~abc~trixie_amd64.deb"])
        self.assertEqual(self.sources(offline=True).hub("library/nginx", "1.30."), [])
        self.assertEqual(self.warnings, [])

    def test_github_tags(self):
        gh = FakeGitHub()
        gh.add("GET", "/repos/Zuplu/postfix-tlspol/git/matching-refs/tags/v1.14.",
               [{"ref": "refs/tags/v1.14.6"}, {"ref": "refs/heads/v1.14.7"}, {"ref": "refs/tags/v1.14.8 x"}])
        self.assertEqual(self.sources(gh.github()).github("Zuplu/postfix-tlspol", "v1.14."), ["v1.14.6"])
        self.assertEqual(gh.calls[0][4], "Bearer token")

    def test_rspamd_pool_for_one_codename(self):
        self.pages[updates.RSPAMD_POOL] = (
            '<a href="rspamd_4.2.4-1~abc~trixie_amd64.deb">rspamd_4.2.4-1~abc~trixie_amd64.deb</a>'
            '<a href="rspamd_4.2.4-1~abc~bookworm_amd64.deb">x</a> rspamd-dbg_4.2.4-1~abc~trixie_amd64.deb'
            ' rspamd_4.2.4-1~abc.dsc')
        self.assertEqual(self.sources().rspamd("trixie"), ["rspamd_4.2.4-1~abc~trixie_amd64.deb"])

    def test_inputs_are_checked(self):
        src = self.sources()
        for call in (lambda: src.hub("Library/nginx", "1."), lambda: src.hub("library/nginx", "1.30./../"),
                     lambda: src.github("a/b c", "v1."), lambda: src.rspamd("trixie_amd64")):
            with self.assertRaises(images.Error):
                call()


class HttpTest(unittest.TestCase):
    def test_docker_hub_digest_with_an_anonymous_token(self):
        requests = []

        def opener(request, timeout):
            requests.append(request)
            if request.full_url.startswith("https://auth.docker.io/"):
                return Response(json.dumps({"token": "t"}).encode())
            return Response(headers={"Docker-Content-Digest": D1})

        self.assertEqual(updates.hub_digest("alpine:3.24", opener), D1)
        self.assertEqual(requests[0].full_url, "https://auth.docker.io/token?service=registry.docker.io"
                                               "&scope=repository%3Alibrary%2Falpine%3Apull")
        self.assertIsNone(requests[0].get_header("Authorization"))
        self.assertEqual((requests[1].get_method(), requests[1].full_url),
                         ("HEAD", "https://registry-1.docker.io/v2/library/alpine/manifests/3.24"))
        self.assertEqual(requests[1].get_header("Authorization"), "Bearer t")
        moved = urllib.request.HTTPRedirectHandler().redirect_request(
            requests[1], None, 307, "Temporary Redirect", {}, "https://elsewhere.example/x")
        self.assertIsNone(moved.get_header("Authorization"))

    def test_only_docker_hub_references(self):
        for ref in ("ghcr.io/mailcow/acme:1.99", "alpine", f"alpine:3.24@{D1}", "a/b/c:1", "${BASE}:1"):
            with self.assertRaises(updates.Error):
                updates.hub_digest(ref, opener=None)

    def test_answers_are_limited(self):
        with mock.patch.object(updates, "MAX_BYTES", 4):
            with self.assertRaises(updates.Error):
                updates.http_get("https://example.org/", lambda request, timeout: Response(b"12345"))
        self.assertEqual(updates.http_get("https://example.org/", lambda request, timeout: Response(b"ok")), "ok")


class PinTest(unittest.TestCase):
    def setUp(self):
        self.files = files()
        self.state = updates.new_state()
        self.src = updates.Sources(self.state, offline=True)

    def test_nginx(self):
        self.state["lookups"]["hub library/nginx 1.30."] = [
            "1.30.7-alpine", "1.30.9-alpine", "1.30.10-alpine", "1.30.11-alpine-slim", "1.30.12-alpine3.23"]
        update = updates.pin_nginx(self.files, self.src)
        self.assertEqual(update, {"version": "1.30.10", "reason": "nginx 1.30.10", "files": {
            "data/Dockerfiles/nginx/Dockerfile": "FROM nginx:1.30.10-alpine\nRUN apk upgrade --no-cache\n"}})
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.6-alpine", "1.30.7-alpine", "1.31.0-alpine"]
        self.assertIsNone(updates.pin_nginx(self.files, self.src))

    def test_clamav_and_postfix_tlspol(self):
        self.state["lookups"]["github Cisco-Talos/clamav clamav-1.4."] = ["clamav-1.4.8", "clamav-1.4.9-rc"]
        update = updates.pin_clamd(self.files, self.src)
        self.assertEqual(update["version"], "1.4.8")
        self.assertIn("\nENV CLAMD_VERSION=1.4.8\n", update["files"]["data/Dockerfiles/clamd/Dockerfile"])
        self.state["lookups"]["github Zuplu/postfix-tlspol v1.14."] = ["v1.14.6", "v1.15.0"]
        update = updates.pin_postfix_tlspol(self.files, self.src)
        self.assertIn("\n    VERSION=1.14.6\n", update["files"]["data/Dockerfiles/postfix-tlspol/Dockerfile"])

    def test_sogo_needs_sope_with_the_same_version(self):
        self.state["lookups"]["github Alinto/sogo SOGo-5.12."] = ["SOGo-5.12.14", "SOGo-5.12.15"]
        self.state["lookups"]["github Alinto/sope SOPE-5.12."] = ["SOPE-5.12.14"]
        update = updates.pin_sogo(self.files, self.src)
        self.assertEqual(update["version"], "5.12.14")
        self.assertEqual(update["files"]["data/Dockerfiles/sogo/Dockerfile"],
                         "# Version: SOGo-5.12.14\nFROM debian:bookworm\nARG SOGO_VERSION=SOGo-5.12.14\n"
                         "ARG SOPE_VERSION=SOPE-5.12.14\nRUN echo SOGo-5.12.130\n")
        self.state["lookups"]["github Alinto/sope SOPE-5.12."] = []
        self.assertIsNone(updates.pin_sogo(self.files, self.src))

    def test_rspamd_needs_both_architectures(self):
        self.state["lookups"]["rspamd trixie"] = [
            "rspamd_4.2.4-1~aaa~trixie_amd64.deb", "rspamd_4.2.4-1~aaa~trixie_arm64.deb",
            "rspamd_4.2.4-2~bbb~trixie_amd64.deb", "rspamd_4.2.4-2~bbb~trixie_arm64.deb",
            "rspamd_4.2.5-1~ccc~trixie_amd64.deb",
            "rspamd_4.3.0-1~ddd~trixie_amd64.deb", "rspamd_4.3.0-1~ddd~trixie_arm64.deb"]
        update = updates.pin_rspamd(self.files, self.src)
        self.assertEqual(update["version"], "4.2.4")
        self.assertEqual(update["files"]["data/Dockerfiles/rspamd/Dockerfile"],
                         "FROM debian:trixie-slim\nARG RSPAMD_VER=rspamd_4.2.4-2~bbb\nARG CODENAME=trixie\n")

    def test_line_endings_stay(self):
        self.files["data/Dockerfiles/nginx/Dockerfile"] = "FROM nginx:1.30.7-alpine\r\nRUN x\r\n"
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.8-alpine"]
        self.assertEqual(updates.pin_nginx(self.files, self.src)["files"]["data/Dockerfiles/nginx/Dockerfile"],
                         "FROM nginx:1.30.8-alpine\r\nRUN x\r\n")

    def test_unexpected_dockerfiles(self):
        for text in ("FROM nginx:1.30.7-alpine\nFROM nginx:1.30.7-alpine\n", "FROM nginx:mainline-alpine\n"):
            self.files["data/Dockerfiles/nginx/Dockerfile"] = text
            with self.assertRaises(updates.Error):
                updates.pin_nginx(self.files, self.src)


class OtherImagesTest(unittest.TestCase):
    def test_patch_versions_with_the_same_suffix(self):
        state = updates.new_state()
        state["lookups"].update({
            "hub library/mariadb 10.11.": ["10.11.21", "10.11.21-noble", "10.11.22-ubi9"],
            "hub library/redis 7.4.": ["7.4.13", "7.4.13-alpine", "7.4.14-alpine3.22"],
            "hub mcuadros/ofelia 0.3.": ["0.3.22"],
        })
        self.assertEqual(updates.other_updates(COMPOSE, updates.Sources(state, offline=True)), {
            "mariadb": {"old": "10.11.20", "new": "10.11.21"},
            "redis": {"old": "7.4.12-alpine", "new": "7.4.13-alpine"}})

    def test_set_other_changes_one_line(self):
        text = "x:\r\n      image: mariadb:10.11.20\r\n      image: mariadb:10.11.200\r\n"
        self.assertEqual(updates.set_other(text, "mariadb", "10.11.20", "10.11.21"),
                         "x:\r\n      image: mariadb:10.11.21\r\n      image: mariadb:10.11.200\r\n")
        with self.assertRaises(updates.Error):
            updates.set_other(text, "mariadb", "10.11.19", "10.11.21")

    def test_base_images(self):
        text = ("FROM --platform=$BUILDPLATFORM golang:1.26-trixie AS builder\nFROM builder AS second\n"
                "FROM scratch\nFROM ${BASE}\nfrom alpine:3.24\nFROM debian:trixie-slim AS final\r\nFROM final\r\n"
                "FROM alpine:3.24\n")
        self.assertEqual(updates.base_refs(text), ["golang:1.26-trixie", "alpine:3.24", "debian:trixie-slim"])


class ScanTest(unittest.TestCase):
    def test_report_of_trivy(self):
        def run(argv, timeout):
            self.assertEqual(argv[:2], [updates.TRIVY, f"ghcr.io/mailcow/nginx@{D1}"])
            with open(argv[2], "w") as f:
                json.dump({"Results": [{"Vulnerabilities": [
                    {"VulnerabilityID": "CVE-1", "PkgName": "openssl", "Severity": "CRITICAL", "FixedVersion": "3.5.1"},
                    {"VulnerabilityID": "CVE-2", "PkgName": "zlib", "Severity": "HIGH", "FixedVersion": ""}]}]}, f)
            return 0, ""

        self.assertEqual(updates.scan(f"ghcr.io/mailcow/nginx@{D1}", run), {"CVE-1 openssl": "CRITICAL"})
        with self.assertRaises(updates.Error):
            updates.scan("ghcr.io/mailcow/nginx:x", lambda argv, timeout: (1, "failed"))

    def test_published_image_is_removed_unless_it_was_there(self):
        for present in (False, True):
            commands = []

            def run(argv, timeout=120):
                commands.append(argv)
                return (0 if present else 1), ""

            found = updates.scan_published("nginx", D1, run, lambda image, run: {"CVE-1 a": "HIGH"})
            self.assertEqual(found, {"CVE-1 a": "HIGH"})
            self.assertEqual(["docker", "image", "rm", f"ghcr.io/mailcow/nginx@{D1}"] in commands, not present)
        with self.assertRaises(images.Error):
            updates.scan_published("nginx", "latest", run)

    def test_trivy_database_version(self):
        self.assertEqual(updates.trivy_db(NOW, lambda image: D1), D1)

        def down(image):
            raise OSError("down")

        for digest_of in (down, lambda image: None):
            self.assertEqual(updates.trivy_db(NOW, digest_of), f"epoch-{NOW // (6 * HOUR)}")


class StateTest(unittest.TestCase):
    def test_only_well_formed_entries_survive(self):
        data = {
            "version": updates.STATE_VERSION,
            "lookups": {"hub library/nginx 1.30.": ["1.30.8-alpine"], "bad": ["1.30.8 alpine"], "worse": "x"},
            "scans": {"acme": scan_entry({"CVE-1 a": "HIGH"}), "nginx": scan_entry({"CVE-1 a": "LOW"}), "x": []},
            "probes": {"acme": probe_entry(), "nginx": probe_entry(bases={"alpine:3.24": "latest"}),
                       "unbound": probe_entry(version="1.26.2; x"), "sogo": probe_entry(time="1")},
            "probe_errors": {"acme": {"time": 1, "published": D1}, "nginx": {"time": None, "published": D1}},
            "dropped": {"acme": {"until": 1, "tag": "2.00"}, "nginx": {"until": 1, "tag": "1.30.8-1\nx"}},
            "left": {"acme": {"from": "1.99", "to": "2.00", "pull": 7}, "nginx": {"from": "1.30.7-1", "to": "x y",
                                                                                  "pull": 7},
                     "redis": {"from": "7.4.12", "to": "7.4.13", "pull": True}, "sogo": {"from": "1", "to": "2"}},
        }
        state = updates.clean_state(json.loads(json.dumps(data)), NOW)
        self.assertEqual(state["lookups"], {"hub library/nginx 1.30.": ["1.30.8-alpine"]})
        for kind in ("scans", "probes", "probe_errors", "dropped", "left"):
            self.assertEqual(list(state[kind]), ["acme"], kind)

    def test_other_versions_and_broken_files_start_fresh(self):
        self.assertEqual(updates.clean_state({"version": 99, "lookups": {"a": ["b"]}}, NOW), updates.new_state())
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state.json")
            self.assertEqual(updates.load_state(path, NOW), updates.new_state())
            with open(path, "w") as f:
                f.write("{")
            self.assertEqual(updates.load_state(path, NOW), updates.new_state())

    def test_times_from_the_future_do_not_survive(self):
        data = {"version": updates.STATE_VERSION,
                "probes": {"acme": probe_entry(time=NOW), "nginx": probe_entry(time=NOW + 1)},
                "probe_errors": {"acme": {"time": NOW, "published": D1}, "nginx": {"time": NOW + 1, "published": D1}},
                "dropped": {"acme": {"until": NOW + updates.DAY, "tag": "2.00"},
                            "nginx": {"until": NOW + updates.DAY + 1, "tag": "1.30.8-1"}}}
        state = updates.clean_state(data, NOW)
        for kind in ("probes", "probe_errors", "dropped"):
            self.assertEqual(list(state[kind]), ["acme"], kind)


class NeedProbeTest(unittest.TestCase):
    INFO = {"tag": "1.99", "digest": D1, "bases": {"alpine:3.24": D2}}

    def need(self, probe=None, scan=None, error=None, info=None, now=NOW):
        state = updates.new_state()
        if probe:
            state["probes"]["acme"] = probe
        if scan is not None:
            state["scans"]["acme"] = scan_entry(scan)
        if error:
            state["probe_errors"]["acme"] = error
        return updates.need_probe(state, "acme", info or self.INFO, now)

    def test_first_time_new_published_image_and_daily(self):
        self.assertTrue(self.need())
        self.assertTrue(self.need(probe_entry(published=D3)))
        self.assertTrue(self.need(probe_entry(time=NOW - updates.DAY)))
        self.assertFalse(self.need(probe_entry(time=NOW - updates.DAY + HOUR)))

    def test_new_base_image(self):
        self.assertTrue(self.need(probe_entry(bases={"alpine:3.24": D3})))
        self.assertTrue(self.need(probe_entry(bases={"alpine:3.23": D2})))
        self.assertFalse(self.need(probe_entry(bases={"alpine:3.24": None})))
        self.assertFalse(self.need(probe_entry(), info=dict(self.INFO, bases={"alpine:3.24": None})))

    def test_new_findings_of_the_published_image(self):
        self.assertTrue(self.need(probe_entry(), scan={"CVE-1 a": "HIGH"}))
        known = probe_entry(published_fixable=["CVE-1 a"], fixable={"CVE-1 a": "HIGH"})
        self.assertFalse(self.need(known, scan={"CVE-1 a": "HIGH"}))
        self.assertTrue(self.need(known, scan={"CVE-1 a": "HIGH", "CVE-2 b": "HIGH"}))

    def test_failed_test_build_waits_a_day(self):
        error = {"time": NOW - HOUR, "published": D1}
        self.assertFalse(self.need(error=error))
        self.assertTrue(self.need(error=dict(error, time=NOW - updates.DAY)))
        self.assertTrue(self.need(error=dict(error, published=D3)))


class RebuildTest(unittest.TestCase):
    def rebuild(self, probe, scan, name="acme", tag="1.99"):
        state = updates.new_state()
        state["probes"][name] = probe
        state["scans"][name] = scan_entry(scan)
        return updates.rebuild(name, {"tag": tag, "digest": D1, "bases": {}}, state)

    def test_fixed_findings(self):
        probe = probe_entry(published_fixable=["CVE-1 a", "CVE-2 b"], fixable={"CVE-2 b": "HIGH"})
        self.assertEqual(self.rebuild(probe, {"CVE-1 a": "CRITICAL", "CVE-2 b": "HIGH", "CVE-3 c": "HIGH"}),
                         {"version": None, "new_version": False, "fixed": {"CVE-1 a": "CRITICAL"}})

    def test_only_checked_findings_count(self):
        self.assertIsNone(self.rebuild(probe_entry(published_fixable=["CVE-1 a"]), {"CVE-3 c": "HIGH"}))
        self.assertIsNone(self.rebuild(probe_entry(published_fixable=["CVE-1 a"], fixable={"CVE-4 d": "HIGH"}),
                                       {"CVE-1 a": "HIGH"}))
        self.assertIsNone(self.rebuild(probe_entry(published=D3, published_fixable=["CVE-1 a"]), {"CVE-1 a": "HIGH"}))

    def test_new_component_version(self):
        self.assertEqual(self.rebuild(probe_entry(version="1.26.3"), {}, "unbound", "1.26.2-1"),
                         {"version": "1.26.3", "new_version": True, "fixed": {}})
        self.assertTrue(self.rebuild(probe_entry(version="1.26.10"), {}, "unbound", "1.26.9-1")["new_version"])
        for version in ("1.26.2", None):
            self.assertIsNone(self.rebuild(probe_entry(version=version), {}, "unbound", "1.26.2-1"))

    def test_never_an_older_version(self):
        probe = probe_entry(version="1.26.2", published_fixable=["CVE-1 a"])
        self.assertEqual(self.rebuild(probe, {"CVE-1 a": "HIGH"}, "unbound", "1.26.2-1"),
                         {"version": "1.26.2", "new_version": False, "fixed": {"CVE-1 a": "HIGH"}})
        self.assertIsNone(self.rebuild(dict(probe, version="1.26.1"), {"CVE-1 a": "HIGH"}, "unbound", "1.26.2-1"))
        self.assertIsNone(self.rebuild(dict(probe, version="1.9.9"), {"CVE-1 a": "HIGH"}, "unbound", "1.26.2-1"))
        self.assertIsNone(self.rebuild(probe, {"CVE-1 a": "HIGH"}, "unbound", "latest"))


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.files = files()
        self.state = updates.new_state()
        self.data = {"master": MASTER, "images": {}, "probe": [], "state": self.state}
        self.published = set()
        self.warnings = []

    def digest_of(self, image):
        return D1 if image in self.published else None

    def plan(self, reserved=None, carried=(), only=None):
        return updates.plan_items(self.files, self.data, self.state, updates.Sources(self.state, offline=True),
                                  self.digest_of, self.warnings.append, reserved, carried, only)

    def test_nothing_to_do(self):
        self.assertEqual(self.plan(), ([], {}, [], []))

    def test_patch_versions_and_rebuilds_in_one_change(self):
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.8-alpine"]
        self.state["lookups"]["hub library/mariadb 10.11."] = ["10.11.21"]
        self.data["images"]["acme"] = {"tag": "1.99", "digest": D1, "bases": {}}
        self.state["scans"]["acme"] = scan_entry({"CVE-1 a": "CRITICAL"})
        self.state["probes"]["acme"] = probe_entry(published_fixable=["CVE-1 a"])
        self.data["images"]["unbound"] = {"tag": "1.26.2-1", "digest": D1, "bases": {}}
        self.state["probes"]["unbound"] = probe_entry(version="1.26.3")
        self.data["images"]["nginx"] = {"tag": "1.30.7-1", "digest": D1, "bases": {}}
        self.state["scans"]["nginx"] = scan_entry({"CVE-1 a": "CRITICAL"})
        self.state["probes"]["nginx"] = probe_entry(published_fixable=["CVE-1 a"])
        self.published.add("ghcr.io/mailcow/nginx:1.30.8-1")
        items, changed, held, skipped = self.plan(reserved={"acme": {"2.00"}})
        self.assertEqual([(i["image"], i["old"], i["new"], i["reasons"], i["fixed"]) for i in items], [
            ("ghcr.io/mailcow/acme", "1.99", "2.01", ["fixes 1 critical"], {"CVE-1 a": "CRITICAL"}),
            ("ghcr.io/mailcow/nginx", "1.30.7-1", "1.30.8-2", ["nginx 1.30.8"], {}),
            ("ghcr.io/mailcow/unbound", "1.26.2-1", "1.26.3-1", ["Unbound 1.26.3 in a fresh build"], {}),
            ("mariadb", "10.11.20", "10.11.21", ["patch version"], {})])
        self.assertEqual(sorted(changed), ["data/Dockerfiles/nginx/Dockerfile", "docker-compose.yml"])
        self.assertEqual(changed["docker-compose.yml"], COMPOSE
                         .replace("acme:1.99", "acme:2.01").replace("nginx:1.30.7-1", "nginx:1.30.8-2")
                         .replace("unbound:1.26.2-1", "unbound:1.26.3-1").replace("mariadb:10.11.20", "mariadb:10.11.21"))
        self.assertEqual((held, skipped, self.warnings), ([], [], []))

    def test_dropped_image_is_held_back_with_its_tag(self):
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.8-alpine"]
        self.state["dropped"]["nginx"] = {"tag": "1.30.8-1", "until": NOW + HOUR}
        held = [{"image": "ghcr.io/mailcow/nginx", "tag": "1.30.8-1", "until": NOW + HOUR}]
        self.assertEqual(self.plan(), ([], {}, held, []))
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.9-alpine"]
        self.assertEqual(self.plan()[0][0]["new"], "1.30.9-1")

    def test_dropped_image_without_a_new_test_build_is_held_back(self):
        self.state["dropped"]["acme"] = {"tag": "2.00", "until": NOW + HOUR}
        held = [{"image": "ghcr.io/mailcow/acme", "tag": "2.00", "until": NOW + HOUR}]
        self.assertEqual(self.plan(), ([], {}, held, []))

    def test_broken_dockerfile_only_skips_its_image(self):
        self.files["data/Dockerfiles/sogo/Dockerfile"] = "FROM debian:bookworm\n"
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.8-alpine"]
        self.assertEqual([i["image"] for i in self.plan()[0]], ["ghcr.io/mailcow/nginx"])
        self.assertEqual(len(self.warnings), 1)
        self.assertTrue(self.warnings[0].startswith("sogo: "))

    def test_free_tags(self):
        self.published.add("ghcr.io/mailcow/acme:2.00")
        self.assertEqual(updates.free_tag("acme", "1.99", None, self.digest_of, {"2.01"}), "2.02")
        self.assertEqual(updates.free_tag("postfix-tlspol", "1.14.5", "1.14.5", self.digest_of), "1.14.5-1")
        with self.assertRaises(updates.Error):
            updates.free_tag("acme", "1.99", None, lambda image: D1)

    def staged(self, *changes):
        text = COMPOSE
        for old, new in changes:
            text = text.replace(old, new)
        return [(publish.compose_refs(text), "staging has")]

    def test_versions_staging_carries_are_left_to_it(self):
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.9-alpine"]
        self.state["lookups"]["hub library/redis 7.4."] = ["7.4.13-alpine"]
        self.data["images"]["unbound"] = {"tag": "1.26.2-1", "digest": D1, "bases": {}}
        self.state["probes"]["unbound"] = probe_entry(version="1.26.3")
        self.assertEqual([i["image"] for i in self.plan(carried=self.staged())[0]],
                         ["ghcr.io/mailcow/nginx", "ghcr.io/mailcow/unbound", "redis"])
        carried = [({}, "#9 has")] + self.staged(
            ("nginx:1.30.7-1", "nginx:1.30.10-2"), ("unbound:1.26.2-1", "unbound:1.26.3-1"),
            ("redis:7.4.12-alpine", "redis:7.4.13-alpine")) + [({"redis": "7.4.14-alpine"}, "#7 had")]
        self.assertEqual(self.plan(carried=carried), ([], {}, [], [
            {"image": "ghcr.io/mailcow/nginx", "why": "nginx 1.30.9", "carried": "staging has 1.30.10-2"},
            {"image": "ghcr.io/mailcow/unbound", "why": "Unbound 1.26.3 in a fresh build",
             "carried": "staging has 1.26.3-1"},
            {"image": "redis", "why": "patch version 7.4.13-alpine", "carried": "staging has 7.4.13-alpine"}]))

    def test_other_versions_in_staging_do_not_count(self):
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.9-alpine"]
        self.state["lookups"]["hub library/redis 7.4."] = ["7.4.13-alpine"]
        for staged in ((("nginx:1.30.7-1", "nginx:1.31.0-1"), ("redis:7.4.12-alpine", "redis:8.0.1-alpine")),
                       (("nginx:1.30.7-1", "nginx:1.30.8-3"), ("redis:7.4.12-alpine", "redis:7.4.13")),
                       (("nginx:1.30.7-1", "nginx:latest"), ("redis:7.4.12-alpine", "redis:7.4.14-bookworm"))):
            items, _, _, skipped = self.plan(carried=self.staged(*staged))
            self.assertEqual(([i["new"] for i in items], skipped), (["1.30.9-1", "7.4.13-alpine"], []), staged)

    def test_fresh_builds_wait_for_a_newer_tag_of_staging_unless_critical(self):
        self.data["images"]["acme"] = {"tag": "1.99", "digest": D1, "bases": {}}
        self.state["scans"]["acme"] = scan_entry({"CVE-1 a": "HIGH"})
        self.state["probes"]["acme"] = probe_entry(published_fixable=["CVE-1 a"])
        self.assertEqual([i["new"] for i in self.plan(carried=self.staged())[0]], ["2.00"])
        newer = self.staged(("acme:1.99", "acme:2.00"))
        self.assertEqual(self.plan(carried=newer),
                         ([], {}, [], [{"image": "ghcr.io/mailcow/acme", "why": "fixes 1 high",
                                        "carried": "staging has 2.00"}]))
        self.state["scans"]["acme"] = scan_entry({"CVE-1 a": "CRITICAL"})
        items, _, _, skipped = self.plan(reserved={"acme": {"2.00"}}, carried=newer)
        self.assertEqual(([i["new"] for i in items], skipped), (["2.01"], []))
        self.data["images"]["unbound"] = {"tag": "1.26.2-1", "digest": D1, "bases": {}}
        self.state["scans"]["unbound"] = scan_entry({"CVE-2 b": "CRITICAL"})
        self.state["probes"]["unbound"] = probe_entry(version="1.26.3", published_fixable=["CVE-2 b"])
        items, _, _, skipped = self.plan(reserved={"acme": {"2.00"}, "unbound": {"1.26.3-1"}},
                                         carried=self.staged(("unbound:1.26.2-1", "unbound:1.26.3-1")))
        self.assertEqual(([i["new"] for i in items], skipped), (["2.01", "1.26.3-2"], []))

    def test_only_given_images_and_fresh_builds_of_the_tested_tag(self):
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.9-alpine"]
        self.state["lookups"]["hub library/redis 7.4."] = ["7.4.13-alpine"]
        self.state["lookups"]["hub library/mariadb 10.11."] = ["10.11.21"]
        self.data["images"]["acme"] = {"tag": "1.99", "digest": D1, "bases": {}}
        self.state["scans"]["acme"] = scan_entry({"CVE-1 a": "HIGH"})
        self.state["probes"]["acme"] = probe_entry(published_fixable=["CVE-1 a"])
        only = {"ghcr.io/mailcow/acme", "redis"}
        self.assertEqual([i["image"] for i in self.plan(only=only)[0]], ["ghcr.io/mailcow/acme", "redis"])
        self.files["docker-compose.yml"] = COMPOSE.replace("acme:1.99", "acme:2.00")
        self.assertEqual([i["image"] for i in self.plan(only=only)[0]], ["redis"])


class TextTest(unittest.TestCase):
    def test_body(self):
        items = [{"image": "ghcr.io/mailcow/acme", "old": "1.99", "new": "2.00", "reasons": ["fixes 1 critical and 1 high"],
                  "fixed": {"CVE-2026-1 openssl": "HIGH", "CVE-2026-2 musl": "CRITICAL"}},
                 {"image": "mariadb", "old": "10.11.20", "new": "10.11.21", "reasons": ["patch version"], "fixed": {}}]
        body = updates.render_body(items, [{"image": "ghcr.io/mailcow/nginx", "tag": "1.30.8-1", "until": 0}])
        self.assertIn("**Fixes 1 critical and 1 high vulnerabilities**", body)
        self.assertIn("\n| ghcr.io/mailcow/acme | 1.99 | 2.00 | fixes 1 critical and 1 high |\n", body)
        self.assertIn("\n| mariadb | 10.11.20 | 10.11.21 | patch version |\n", body)
        self.assertIn("\n- ghcr.io/mailcow/acme: CVE-2026-2 (musl), CVE-2026-1 (openssl)\n", body)
        self.assertIn("\n- ghcr.io/mailcow/nginx:1.30.8-1, next try after 1970-01-01 00:00 UTC\n", body)
        self.assertNotIn("@", body)
        self.assertNotIn("CI run failed", body)
        self.assertIn("\n**The last CI run failed outside the image builds**", updates.render_body(items, [], True))
        self.assertNotIn("Left to staging", body)
        body = updates.render_body(items, [], skipped=[{"image": "redis", "why": "patch version 7.4.13",
                                                         "carried": "#7 with the label staging had 7.4.13"}])
        self.assertIn("\nLeft to staging, they come with the next release:\n"
                      "- redis: patch version 7.4.13, #7 with the label staging had 7.4.13\n", body)

    def test_staging_body(self):
        items = [{"image": "ghcr.io/mailcow/nginx", "old": "1.30.7-1", "new": "1.30.9-1", "reasons": ["nginx 1.30.9"],
                  "fixed": {}}]
        body = updates.staging_body(items)
        self.assertIn("with the label `staging`", body)
        self.assertIn("\n| ghcr.io/mailcow/nginx | 1.30.7-1 | 1.30.9-1 | nginx 1.30.9 |\n", body)

    def test_findings_critical_first_and_the_rest_counted(self):
        found = {f"CVE-{i:02d} pkg": "HIGH" for i in range(20)}
        found.update({"CVE-99 x": "CRITICAL", "GHSA-1 @scope/pkg": "HIGH"})
        text = updates.findings_text(found)
        self.assertTrue(text.startswith("CVE-99 (x), CVE-00 (pkg), "))
        self.assertTrue(text.endswith(", CVE-13 (pkg) and 7 more"))

    def test_close_comment_and_commit_message(self):
        self.assertIn("master has everything", updates.close_comment([]))
        self.assertIn("until 1970-01-01 01:00 UTC", updates.close_comment([{"until": 7200}, {"until": 3600}]))
        skipped = [{"image": "redis"}]
        self.assertIn("staging brings the remaining updates", updates.close_comment([], skipped))
        self.assertTrue(updates.close_comment([{"until": 3600}], skipped).endswith(
            "Staging brings the other updates with the next release."))
        self.assertTrue(updates.commit_message([], updates.STAGING_TITLE).startswith(updates.STAGING_TITLE + "\n"))
        items = [{"image": "mariadb", "old": "10.11.20", "new": "10.11.21", "reasons": ["patch version"]}]
        self.assertEqual(updates.commit_message(items),
                         f"{updates.TITLE}\n\n- mariadb 10.11.20 -> 10.11.21: patch version\n")

    def test_blob_sha_matches_git(self):
        self.assertEqual(updates.blob_sha("x\n"), "587be6b4c3f93f93c489c0111bba5596147a26cb")

    def test_reviewers(self):
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(updates.reviewers_from(" lynn, niklas ,, @x, a b"), ["lynn", "niklas"])
        self.assertEqual(updates.reviewers_from(None), [])


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.cleanup)
        self.gh = FakeGitHub()
        self.gh.add("GET", "/repos/Alinto/sogo/git/matching-refs/tags/SOGo-5.12.", [{"ref": "refs/tags/SOGo-5.12.14"}])
        self.state = updates.new_state()
        self.scanned, self.commands, self.warnings = [], [], []
        self.db = D3

    def digest_of(self, image):
        if image == updates.TRIVY_DB:
            return self.db
        return None if image == "ghcr.io/mailcow/clamd:1.4.7-1" else D1

    def base_digest(self, ref):
        if ref == "debian:bookworm":
            raise updates.Error("Docker Hub answered HTTP 429")
        return D2

    def get(self, url):
        if "/repositories/nginx/" in url:
            return json.dumps({"results": [{"name": "1.30.8-alpine"}], "next": None})
        raise updates.Error("example.org answered HTTP 503")

    def scan_image(self, image, run):
        self.scanned.append(image)
        return {"CVE-1 a": "HIGH"} if "/acme@" in image else {}

    def fake_run(self, argv, timeout=120):
        self.commands.append(argv)
        return (1, "") if argv[:3] == ["docker", "image", "inspect"] else (0, "")

    def check(self):
        return updates.check(self.repo.root, self.state, self.gh.github(), NOW, self.fake_run, self.digest_of,
                             self.base_digest, self.get, self.scan_image, self.warnings.append)

    def test_first_run(self):
        result = self.check()
        self.assertEqual((result["master"], result["db"]), (self.repo.head, D3))
        self.assertEqual(sorted(result["images"]), ["acme", "nginx", "postfix-tlspol", "rspamd", "sogo", "unbound"])
        self.assertEqual(result["images"]["postfix-tlspol"],
                         {"tag": "1.14.5", "digest": D1, "bases": {"golang:1.26-trixie": D2, "debian:trixie-slim": D2}})
        self.assertEqual(result["images"]["sogo"]["bases"], {"debian:bookworm": None})
        self.assertEqual(result["probe"], sorted(result["images"]))
        self.assertEqual(self.state["scans"]["acme"], {"digest": D1, "db": D3, "fixable": {"CVE-1 a": "HIGH"}})
        self.assertEqual(self.state["lookups"]["hub library/nginx 1.30."], ["1.30.8-alpine"])
        self.assertEqual(self.state["lookups"]["github Alinto/sogo SOGo-5.12."], ["SOGo-5.12.14"])
        self.assertIn("ghcr.io/mailcow/clamd:1.4.7-1 is not published", self.warnings)
        self.assertIn("base image debian:bookworm: Docker Hub answered HTTP 429", self.warnings)
        self.assertEqual(len([c for c in self.commands if c[:3] == ["docker", "image", "rm"]]), 6)

    def test_scans_again_only_for_a_new_database(self):
        self.check()
        self.scanned.clear()
        self.check()
        self.assertEqual(self.scanned, [])
        self.db = "sha256:" + "d" * 64
        self.check()
        self.assertEqual(len(self.scanned), 6)

    def test_saved_base_digest_counts_when_docker_hub_does_not_answer(self):
        self.state["probes"]["sogo"] = probe_entry(bases={"debian:bookworm": D3})
        result = self.check()
        self.assertEqual(result["images"]["sogo"]["bases"], {"debian:bookworm": D3})
        self.assertNotIn("sogo", result["probe"])

    def test_failed_scan_keeps_the_last_result(self):
        self.state["scans"]["acme"] = {"digest": D1, "db": "old", "fixable": {"CVE-0 z": "HIGH"}}

        def scan_image(image, run):
            raise updates.Error("scanning failed")

        self.scan_image = scan_image
        self.check()
        self.assertEqual(self.state["scans"]["acme"]["db"], "old")


class ProbeTest(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.cleanup)
        self.commands = []
        self.version_output = "Version 1.26.3\n"
        self.build_code = 0

    def fake_run(self, argv, timeout=120):
        self.commands.append(argv)
        if argv[:2] == ["docker", "build"]:
            return self.build_code, "build log"
        if argv[:2] == ["docker", "run"]:
            return 0, self.version_output
        return 0, ""

    def probe(self, name):
        with mock.patch.object(images, "run", self.fake_run):
            return updates.probe(self.repo.root, name, self.fake_run, lambda image, run: {"CVE-1 a": "HIGH"})

    def test_fresh_build_of_an_own_image(self):
        self.assertEqual(self.probe("acme"), {"name": "acme", "version": None, "fixable": {"CVE-1 a": "HIGH"}})
        dockerfiles = os.path.join(self.repo.root, "data", "Dockerfiles")
        self.assertEqual(self.commands, [
            ["docker", "build", "--pull", "--no-cache", "--load", "--tag", "ghcr.io/mailcow-probe/acme:probe",
             "--build-context", f"pm={dockerfiles}/pm", f"{dockerfiles}/acme"],
            ["docker", "image", "rm", "ghcr.io/mailcow-probe/acme:probe"]])

    def test_version_of_the_component(self):
        self.assertEqual(self.probe("unbound")["version"], "1.26.3")
        self.assertEqual(self.probe("sogo")["version"], "5.12.13")
        self.assertEqual([c for c in self.commands if c[:2] == ["docker", "run"]], [
            ["docker", "run", "--rm", "--network", "none", "--entrypoint", "unbound",
             "ghcr.io/mailcow-probe/unbound:probe", "-V"]])

    def test_failures(self):
        self.build_code = 1
        with self.assertRaises(updates.Error):
            self.probe("unbound")
        self.assertEqual(len(self.commands), 1)
        self.build_code, self.version_output = 0, "unexpected"
        with self.assertRaises(images.Error):
            self.probe("unbound")
        self.assertEqual(self.commands[-1], ["docker", "image", "rm", "ghcr.io/mailcow-probe/unbound:probe"])
        for name in ("backup", "acme --push", "../acme"):
            with self.assertRaises((updates.Error, images.Error)):
                self.probe(name)


class ReadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def write(self, name, data):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w") as f:
            json.dump(data, f)
        return path

    def test_result_of_check(self):
        data = {"master": MASTER, "images": {"acme": {"tag": "1.99", "digest": D1, "bases": {"alpine:3.24": None}}},
                "probe": ["acme", "other"], "state": {"version": 1, "lookups": {"a": ["b"]}}, "state_hash": "h"}
        result = updates.read_check(self.write("check.json", data), NOW)
        self.assertEqual((result["probe"], result["state"]["lookups"]), (["acme"], {"a": ["b"]}))
        for change in ({"master": "main"}, {"probe": "acme"},
                       {"images": {"acme": {"tag": "1.99", "digest": "sha256:1", "bases": {}}}},
                       {"images": {"Acme": {"tag": "1.99", "digest": D1, "bases": {}}}},
                       {"images": {"acme": {"tag": "1.99", "digest": D1, "bases": {"alpine:3.24": "latest"}}}}):
            with self.assertRaises((updates.Error, images.Error)):
                updates.read_check(self.write("check.json", dict(data, **change)), NOW)

    def test_results_of_the_test_builds(self):
        self.write("probe-acme.json", {"name": "acme", "version": None, "fixable": {"CVE-1 a": "HIGH", "x": "LOW"}})
        self.write("probe-unbound.json", {"name": "unbound", "version": "1.26.3", "fixable": {}})
        self.write("probe-nginx.json", {"name": "nginx", "version": "1.30.8-alpine", "fixable": {}})
        self.write("probe-sogo.json", {"name": "rspamd", "version": None, "fixable": {}})
        self.assertEqual(updates.read_probes(self.tmp.name, ["acme", "unbound", "nginx", "sogo", "clamd"]), {
            "acme": {"version": None, "fixable": {"CVE-1 a": "HIGH"}},
            "unbound": {"version": "1.26.3", "fixable": {}}})


class FailedImagesTest(unittest.TestCase):
    FAILED = ci_run(id=5, created="2026-12-14T10:00:00Z", conclusion="failure", sha=HEAD, branch=updates.BRANCH)

    def test_only_the_last_run_counts(self):
        gh = FakeGitHub()
        gh.add("GET", "/actions/runs/5/jobs", {"jobs": [
            {"name": "image nginx", "conclusion": "failure"}, {"name": "build unbound arm64", "conclusion": "failure"},
            {"name": "build sogo amd64", "conclusion": "cancelled"},
            {"name": "build acme amd64", "conclusion": "success"}]})
        later = dict(self.FAILED, id=6, created_at="2026-12-14T11:00:00Z", conclusion="success")
        for runs, expected in (
                ([], (set(), False)), ([self.FAILED], ({"nginx", "unbound"}, False)),
                ([self.FAILED, dict(later, status="in_progress", conclusion=None)], (set(), False)),
                ([self.FAILED, later], (set(), False)),
                ([self.FAILED, dict(later, event="pull_request")], ({"nginx", "unbound"}, False)),
                ([dict(self.FAILED, head_branch=updates.STAGING_BRANCH)], (set(), False))):
            gh.add("GET", "/actions/workflows/maintenance_ci.yml/runs", {"workflow_runs": runs})
            self.assertEqual(updates.failed_images(gh.github(), HEAD, updates.BRANCH), expected)
        query = [c[2] for c in gh.calls if c[1] == "/actions/workflows/maintenance_ci.yml/runs"][-1]
        self.assertEqual(urllib.parse.parse_qs(query), {"event": ["push"], "branch": [updates.BRANCH], "head_sha": [HEAD]})

    def test_jobs_of_no_image(self):
        gh = FakeGitHub()
        gh.add("GET", "/actions/workflows/maintenance_ci.yml/runs", {"workflow_runs": [self.FAILED]})
        for jobs, expected in (([(f"stack sha256:{'1' * 64}", "failure")], (set(), True)),
                               ([("unit", "failure"), ("image nginx", "failure")], ({"nginx"}, True)),
                               ([("stack ", "skipped")], (set(), False))):
            gh.add("GET", "/actions/runs/5/jobs", {"jobs": [{"name": name, "conclusion": end} for name, end in jobs]})
            self.assertEqual(updates.failed_images(gh.github(), HEAD, updates.BRANCH), expected)


class CollectTest(unittest.TestCase):
    def setUp(self):
        self.repo = Repo()
        self.addCleanup(self.repo.cleanup)
        self.staging = Repo()
        self.addCleanup(self.staging.cleanup)
        self.gh = FakeGitHub()
        self.gh.add("GET", "/pulls", [])
        pushed(self.gh)
        self.gh.add("GET", "/pulls/7/reviews", [])
        self.gh.add("GET", "/collaborators/lynn/permission", {"role_name": "admin"})
        self.gh.add("GET", "/collaborators/helper/permission", {"role_name": "write"})
        self.gh.add("GET", "/actions/workflows/maintenance_ci.yml/runs", {"workflow_runs": []})
        self.state = updates.new_state()
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.8-alpine"]
        self.master = self.repo.head
        self.data = {"master": self.master, "images": {}, "probe": [], "state": self.state, "state_hash": ""}
        self.warnings = []

    def collect(self, probes=None):
        return updates.collect(self.repo.root, self.data, probes or {}, self.gh.github(), NOW, lambda image: None,
                               self.warnings.append, self.staging.root)

    def branch(self, written, based=True):
        self.gh.add("GET", "/git/ref/heads/maint/updates", {"object": {"sha": HEAD}})
        self.gh.add("GET", f"/compare/{self.master}...{HEAD}", {
            "merge_base_commit": {"sha": self.master if based else "3" * 40}, "behind_by": 0 if based else 2,
            "files": [{"filename": f["path"], "sha": updates.blob_sha(f["content"])} for f in written]})

    def failed_ci(self, *jobs):
        self.gh.add("GET", "/actions/workflows/maintenance_ci.yml/runs", {"workflow_runs": [FailedImagesTest.FAILED]})
        self.gh.add("GET", "/actions/runs/5/jobs", {"jobs": [{"name": job, "conclusion": "failure"} for job in jobs]})

    def test_checkout_has_to_be_the_commit_of_the_check(self):
        self.data["master"] = MASTER
        with self.assertRaises(updates.Error):
            self.collect()
        self.assertEqual(self.gh.calls, [])

    def test_new_branch(self):
        plan = self.collect()
        self.assertEqual((plan["action"], plan["branch_head"]), ("write", None))
        self.assertEqual([(f["path"], f["mode"]) for f in plan["files"]],
                         [("data/Dockerfiles/nginx/Dockerfile", "100644"), ("docker-compose.yml", "100644")])
        self.assertIn("\n- ghcr.io/mailcow/nginx 1.30.7-1 -> 1.30.8-1: nginx 1.30.8\n", plan["message"])
        self.assertIn("\n| ghcr.io/mailcow/nginx | 1.30.7-1 | 1.30.8-1 | nginx 1.30.8 |\n", plan["body"])
        self.assertEqual([c for c in self.gh.calls if c[0] != "GET"], [])
        self.assertEqual(self.warnings, [])

    def test_branch_with_the_same_changes_stays(self):
        written = self.collect()["files"]
        self.branch(written)
        plan = self.collect()
        self.assertEqual((plan["action"], plan["branch_head"]), ("open", HEAD))
        body = self.collect()["body"]
        self.gh.add("GET", "/pulls", [bot_pull(body=body)])
        plan = self.collect()
        self.assertEqual((plan["action"], plan["reason"]), ("none", "#7 is up to date"))
        self.gh.add("GET", "/pulls", [bot_pull(body="old")])
        self.assertEqual(self.collect()["action"], "body")

    def test_branch_behind_master_or_with_other_changes_is_written_again(self):
        written = self.collect()["files"]
        self.branch(written, based=False)
        plan = self.collect()
        self.assertEqual((plan["action"], plan["branch_head"]), ("write", HEAD))
        self.branch(written[:1])
        self.assertEqual(self.collect()["action"], "write")

    def test_pull_request_without_updates_is_closed(self):
        self.state["lookups"].clear()
        self.gh.add("GET", "/pulls", [bot_pull()])
        for reviews in ([], [review("helper", "APPROVED", HEAD)], [review("lynn", "APPROVED", "3" * 40)]):
            self.gh.add("GET", "/pulls/7/reviews", reviews)
            plan = self.collect()
            self.assertEqual((plan["action"], plan["pull"], plan["pull_head"]), ("close", 7, HEAD))
            self.assertIn("master has everything", plan["comment"])

    def test_frozen_pull_requests_stay_as_they_are(self):
        self.state["lookups"].clear()
        by_hand = "the last commit was pushed by hand"
        for pull, reviews, push, reason in (
                (bot_pull(labels=["hold"]), [], (BOT_LOGIN, HEAD), "label hold"),
                (bot_pull(draft=True), [], (BOT_LOGIN, HEAD), "draft"),
                (bot_pull(), [review("lynn", "APPROVED", HEAD)], (BOT_LOGIN, HEAD), "approved by lynn"),
                (bot_pull(), [], ("lynn", HEAD), by_hand),
                (bot_pull(), [], ("other-app[bot]", HEAD), by_hand),
                (bot_pull(), [], (BOT_LOGIN, PARENT), by_hand),
                (bot_pull(labels=["staging", "hold"]), [], (BOT_LOGIN, HEAD), "label hold"),
                (bot_pull(labels=["staging"]), [], ("lynn", HEAD), by_hand)):
            self.gh.add("GET", "/pulls", [pull])
            self.gh.add("GET", "/pulls/7/reviews", reviews)
            pushed(self.gh, login=push[0], sha=push[1])
            plan = self.collect()
            self.assertEqual((plan["action"], plan["reason"]), ("none", f"#7 is left alone: {reason}"))

    def test_only_a_push_of_the_bot_counts_not_the_author_of_the_commit(self):
        self.state["lookups"].clear()
        self.gh.add("GET", "/pulls", [bot_pull()])
        self.gh.add("GET", f"/commits/{HEAD}", {"author": {"login": BOT_LOGIN, "type": "Bot"}, "commit": {
            "author": {"email": f"1+{BOT_LOGIN}@users.noreply.github.com"}}})
        pushed(self.gh, login="lynn")
        self.assertEqual(self.collect()["reason"], "#7 is left alone: the last commit was pushed by hand")
        query = [c[2] for c in self.gh.calls if c[1] == "/activity"][-1]
        self.assertEqual(urllib.parse.parse_qs(query),
                         {"ref": ["refs/heads/maint/updates"], "direction": ["desc"], "per_page": ["1"]})
        gh = publish.GitHub(REPO, "token", opener=self.gh.opener)
        pushed(self.gh)
        self.assertEqual(updates.frozen(gh, bot_pull()), "the last commit was pushed by hand")

    def test_images_that_failed_in_ci_are_left_out_for_a_day(self):
        self.gh.add("GET", "/pulls", [bot_pull()])
        self.failed_ci("build nginx arm64", "unit")
        self.gh.add("GET", f"/contents/docker-compose.yml?ref={HEAD}",
                    content(COMPOSE.replace("nginx:1.30.7-1", "nginx:1.30.8-1")))
        self.state["probes"]["nginx"] = probe_entry()
        plan = self.collect()
        self.assertEqual(self.state["dropped"], {"nginx": {"tag": "1.30.8-1", "until": NOW + updates.DAY}})
        self.assertNotIn("nginx", self.state["probes"])
        self.assertEqual(plan["action"], "close")
        self.assertIn("left out until", plan["comment"])
        self.assertEqual(self.warnings, ["nginx is left out for a day, its CI build failed"])

    def test_rebuild_that_failed_in_ci_is_named_when_closing(self):
        self.state["lookups"].clear()
        self.gh.add("GET", "/pulls", [bot_pull()])
        self.failed_ci("image acme")
        self.gh.add("GET", f"/contents/docker-compose.yml?ref={HEAD}",
                    content(COMPOSE.replace("acme:1.99", "acme:2.00")))
        self.data["images"]["acme"] = {"tag": "1.99", "digest": D1, "bases": {}}
        self.state["scans"]["acme"] = scan_entry({"CVE-1 a": "HIGH"})
        self.state["probes"]["acme"] = probe_entry(published_fixable=["CVE-1 a"])
        plan = self.collect()
        self.assertEqual(self.state["dropped"], {"acme": {"tag": "2.00", "until": NOW + updates.DAY}})
        self.assertEqual(plan["action"], "close")
        self.assertIn("left out until", plan["comment"])

    def test_other_ci_failures_are_shown_in_the_pull_request(self):
        self.failed_ci("stack")
        written = self.collect()["files"]
        self.branch(written)
        self.gh.add("GET", "/pulls", [bot_pull(body="old")])
        plan = self.collect()
        self.assertEqual((plan["action"], self.state["dropped"]), ("body", {}))
        self.assertIn("**The last CI run failed outside the image builds**", plan["body"])
        self.assertEqual(self.warnings, ["the last CI run of #7 failed outside the image builds"])

    def test_dropped_images_come_back_after_a_day(self):
        self.state["dropped"]["nginx"] = {"tag": "1.30.8-1", "until": NOW}
        self.assertEqual(self.collect()["action"], "write")
        self.assertEqual(self.state["dropped"], {})

    def test_tags_of_nightly_are_left_to_it(self):
        self.gh.add("GET", "/contents/docker-compose.yml?ref=nightly",
                    content(COMPOSE.replace("nginx:1.30.7-1", "nginx:1.30.8-1")))
        self.assertEqual(self.collect()["items"][0]["new"], "1.30.8-2")

    def test_updates_of_staging_and_of_its_pull_request_are_left_to_them(self):
        self.staging.write("docker-compose.yml", COMPOSE.replace("nginx:1.30.7-1", "nginx:1.30.8-1"))
        plan = self.collect()
        self.assertEqual((plan["action"], plan["items"], plan["reason"]), ("none", [], "nothing to update"))
        self.gh.add("GET", "/pulls", [bot_pull()])
        plan = self.collect()
        self.assertEqual(plan["action"], "close")
        self.assertIn("staging brings the remaining updates", plan["comment"])
        self.staging.write("docker-compose.yml", COMPOSE)
        self.gh.add("GET", "/pulls", [staging_pull()])
        pushed(self.gh, updates.STAGING_BRANCH, TARGET_HEAD)
        self.gh.add("GET", f"/contents/docker-compose.yml?ref={TARGET_HEAD}",
                    content(COMPOSE.replace("nginx:1.30.7-1", "nginx:1.30.8-1")))
        self.assertEqual(self.collect()["items"], [])
        self.gh.add("GET", f"/contents/docker-compose.yml?ref={TARGET_HEAD}",
                    content(COMPOSE.replace("nginx:1.30.7-1", "nginx:1.30.7-2")))
        self.assertEqual(self.collect()["items"][0]["new"], "1.30.8-1")

    def test_pull_request_against_staging_carries_only_what_the_bot_pushed(self):
        self.gh.add("GET", "/pulls", [staging_pull()])
        pushed(self.gh, updates.STAGING_BRANCH, TARGET_HEAD, login="helper")
        self.gh.add("GET", f"/contents/docker-compose.yml?ref={TARGET_HEAD}",
                    content(COMPOSE.replace("nginx:1.30.7-1", "nginx:1.30.8-1")))
        plan = self.collect()
        self.assertEqual([(i["image"], i["new"]) for i in plan["items"]], [("ghcr.io/mailcow/nginx", "1.30.8-2")])

    def test_branch_with_another_history_is_written_again(self):
        written = self.collect()["files"]
        self.branch(written)
        self.gh.add("GET", f"/compare/{self.master}...{HEAD}", {"message": "No common ancestor"}, status=404)
        plan = self.collect()
        self.assertEqual((plan["action"], plan["branch_head"]), ("write", HEAD))

    def label_staging(self, *changes):
        self.state["lookups"]["hub library/mariadb 10.11."] = ["10.11.21"]
        self.gh.add("GET", "/pulls", [bot_pull(labels=["staging"])])
        self.gh.add("GET", f"/commits/{HEAD}", {"parents": [{"sha": PARENT}]})
        text = COMPOSE
        for old, new in changes or (("nginx:1.30.7-1", "nginx:1.30.8-1"), ("mariadb:10.11.20", "mariadb:10.11.21")):
            text = text.replace(old, new)
        self.gh.add("GET", f"/contents/docker-compose.yml?ref={PARENT}", content(COMPOSE))
        self.gh.add("GET", f"/contents/docker-compose.yml?ref={HEAD}", content(text))

    def commit_staging(self, dockerfile, compose):
        self.staging.write("data/Dockerfiles/nginx/Dockerfile", dockerfile)
        self.staging.write("docker-compose.yml", compose)
        self.staging.git("commit", "-q", "-a", "-m", "staging")
        return self.staging.git("rev-parse", "HEAD").strip()

    def test_label_staging_moves_the_updates_on_top_of_staging(self):
        sha = self.commit_staging(DOCKERFILES["nginx"] + "RUN true\n",
                                  COMPOSE.replace("acme:1.99", "acme:2.00").replace("nginx:1.30.7-1", "nginx:1.30.7-2"))
        self.label_staging()
        self.gh.add("GET", "/pulls/7/reviews", [review("lynn", "APPROVED", HEAD)])
        self.data["images"]["acme"] = {"tag": "1.99", "digest": D1, "bases": {}}
        self.state["scans"]["acme"] = scan_entry({"CVE-1 a": "HIGH"})
        self.state["probes"]["acme"] = probe_entry(published_fixable=["CVE-1 a"])
        plan = self.collect()
        self.assertEqual((plan["action"], plan["pull"], plan["pull_head"], plan["staging"], plan["target"],
                          plan["branch_head"]), ("move", 7, HEAD, sha, None, None))
        self.assertEqual([(i["image"], i["old"], i["new"]) for i in plan["items"]],
                         [("ghcr.io/mailcow/nginx", "1.30.7-2", "1.30.8-1"), ("mariadb", "10.11.20", "10.11.21")])
        written = {f["path"]: f["content"] for f in plan["files"]}
        self.assertEqual(written["data/Dockerfiles/nginx/Dockerfile"],
                         "FROM nginx:1.30.8-alpine\nRUN apk upgrade --no-cache\nRUN true\n")
        self.assertIn("acme:2.00", written["docker-compose.yml"])
        self.assertEqual((plan["title"], plan["message"].splitlines()[0]),
                         (updates.STAGING_TITLE, updates.STAGING_TITLE))
        self.assertIn("with the label `staging`", plan["body"])
        self.assertEqual([c for c in self.gh.calls if c[0] != "GET"], [])

    def test_second_move_joins_the_pull_request_against_staging(self):
        sha = self.staging.head
        self.label_staging(("nginx:1.30.7-1", "nginx:1.30.8-1"))
        self.gh.add("GET", "/pulls", [bot_pull(labels=["staging"]), staging_pull()])
        self.gh.add("GET", f"/commits/{TARGET_HEAD}", {"parents": [{"sha": "a" * 40}]})
        pushed(self.gh, updates.STAGING_BRANCH, TARGET_HEAD)
        self.gh.add("GET", f"/contents/docker-compose.yml?ref={'a' * 40}", content(COMPOSE))
        self.gh.add("GET", f"/contents/docker-compose.yml?ref={TARGET_HEAD}",
                    content(COMPOSE.replace("mariadb:10.11.20", "mariadb:10.11.21")))
        self.gh.add("GET", "/git/ref/heads/maint/updates-staging", {"object": {"sha": TARGET_HEAD}})
        self.gh.add("GET", f"/compare/{sha}...{TARGET_HEAD}",
                    {"merge_base_commit": {"sha": "a" * 40}, "behind_by": 1})
        plan = self.collect()
        self.assertEqual((plan["action"], plan["target"], plan["branch_head"]), ("move", 9, TARGET_HEAD))
        self.assertEqual([i["image"] for i in plan["items"]], ["ghcr.io/mailcow/nginx", "mariadb"])
        written = [{"filename": f["path"], "sha": updates.blob_sha(f["content"])} for f in plan["files"]]
        self.gh.add("GET", f"/compare/{sha}...{TARGET_HEAD}",
                    {"merge_base_commit": {"sha": sha}, "behind_by": 0, "files": written})
        plan = self.collect()
        self.assertEqual((plan["action"], plan["files"], len(plan["items"])), ("move", [], 2))
        self.gh.add("GET", "/pulls", [bot_pull(labels=["staging"]), staging_pull(labels=["hold"])])
        plan = self.collect()
        self.assertEqual((plan["action"], plan["reason"]), ("none", "#7 waits, #9 is left alone: label hold"))

    def test_move_when_staging_has_everything_closes(self):
        compose = COMPOSE.replace("nginx:1.30.7-1", "nginx:1.30.8-1").replace("mariadb:10.11.20", "mariadb:10.11.21")
        self.commit_staging("FROM nginx:1.30.8-alpine\nRUN apk upgrade --no-cache\n", compose)
        self.label_staging()
        plan = self.collect()
        self.assertEqual((plan["action"], plan["items"], plan["files"]), ("move", [], []))
        self.assertEqual(plan["reason"], "staging takes none of the updates of #7, it gets closed")
        self.assertEqual(self.state["left"], {
            "ghcr.io/mailcow/nginx": {"from": "1.30.7-1", "to": "1.30.8-1", "pull": 7},
            "mariadb": {"from": "10.11.20", "to": "10.11.21", "pull": 7}})

    def closed_pull(self, number=7, labels=("staging",), merged=False, status=200):
        self.gh.add("GET", f"/pulls/{number}", {
            "number": number, "state": "closed", "merged_at": "2026-12-14T10:00:00Z" if merged else None,
            "labels": [{"name": label} for label in labels]}, status=status)

    def test_label_staging_leaves_the_versions_out_for_master_until_the_next_release(self):
        self.label_staging()
        self.assertEqual(self.collect()["action"], "move")
        self.gh.add("GET", "/pulls", [])
        self.closed_pull()
        plan = self.collect()
        self.assertEqual((plan["action"], plan["items"]), ("none", []))
        self.assertIn("- ghcr.io/mailcow/nginx: nginx 1.30.8, #7 with the label staging had 1.30.8-1\n", plan["body"])
        self.state["lookups"]["hub library/nginx 1.30."] = ["1.30.9-alpine"]
        self.assertEqual([(i["image"], i["new"]) for i in self.collect()["items"]],
                         [("ghcr.io/mailcow/nginx", "1.30.9-1")])
        self.assertEqual(len([c for c in self.gh.calls if c[1] == "/pulls/7"]), 2)
        self.closed_pull(labels=())
        self.assertEqual([i["image"] for i in self.collect()["items"]], ["ghcr.io/mailcow/nginx", "mariadb"])
        self.assertEqual(self.state["left"], {})

    def test_left_versions_count_while_master_keeps_its_tag_and_the_pull_request_its_label(self):
        master = publish.compose_refs(COMPOSE)
        self.state["left"] = {"mariadb": {"from": "10.11.20", "to": "10.11.21", "pull": 7},
                              "redis": {"from": "7.4.11-alpine", "to": "7.4.12-alpine", "pull": 7},
                              "ghcr.io/mailcow/acme": {"from": "1.99", "to": "2.00", "pull": 8}}
        self.closed_pull()
        self.closed_pull(8)
        gh = self.gh.github()
        self.assertEqual(updates.left_refs(gh, self.state, master),
                         {7: {"mariadb": "10.11.21"}, 8: {"ghcr.io/mailcow/acme": "2.00"}})
        self.assertNotIn("redis", self.state["left"])
        for answer in ({"merged": True}, {"labels": ("hold",)}, {"status": 404}):
            self.state["left"]["ghcr.io/mailcow/acme"] = {"from": "1.99", "to": "2.00", "pull": 8}
            self.closed_pull(8, **answer)
            self.assertEqual(updates.left_refs(gh, self.state, master), {7: {"mariadb": "10.11.21"}}, answer)
            self.assertNotIn("ghcr.io/mailcow/acme", self.state["left"])
        self.gh.add("GET", "/pulls/7", dict(bot_pull(labels=["staging"]), state="open"))
        self.assertEqual((updates.left_refs(gh, self.state, master), self.state["left"]), ({}, {}))

    def test_move_needs_a_single_commit_of_the_bot(self):
        self.label_staging()
        self.gh.add("GET", f"/commits/{HEAD}", {"parents": [{"sha": PARENT}, {"sha": MASTER}]})
        with self.assertRaisesRegex(updates.Error, "no single commit of the bot"):
            self.collect()
        self.assertEqual(self.state["left"], {})

    def test_move_waits_when_the_updates_for_staging_fail(self):
        self.label_staging()
        plan = updates.collect(self.repo.root, self.data, {}, self.gh.github(), NOW, lambda image: D1,
                               self.warnings.append, self.staging.root)
        self.assertEqual((plan["action"], plan["reason"]), ("none", "#7 waits, the updates for staging failed"))
        self.assertTrue(self.warnings[0].startswith("nginx: no free tag"))
        self.assertEqual(self.state["left"], {})

    def test_results_of_the_test_builds_are_kept(self):
        self.state["lookups"].clear()
        info = {"tag": "1.99", "digest": D1, "bases": {"alpine:3.24": D2}}
        self.data["images"] = {"acme": info, "unbound": dict(info, tag="1.26.2-1")}
        self.data["probe"] = ["acme", "unbound"]
        self.state["scans"]["acme"] = scan_entry({"CVE-1 a": "HIGH"})
        self.state["scans"]["gone"] = scan_entry({})
        plan = self.collect({"acme": {"version": None, "fixable": {}}})
        self.assertEqual(self.state["probes"]["acme"], {
            "time": NOW, "published": D1, "bases": {"alpine:3.24": D2}, "published_fixable": ["CVE-1 a"],
            "version": None, "fixable": {}})
        self.assertEqual(self.state["probe_errors"], {"unbound": {"time": NOW, "published": D1}})
        self.assertNotIn("gone", self.state["scans"])
        self.assertEqual([(i["image"], i["new"], i["reasons"]) for i in plan["items"]],
                         [("ghcr.io/mailcow/acme", "2.00", ["fixes 1 high"])])


class ApplyTest(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.gh.add("GET", "/pulls", [])
        pushed(self.gh)
        self.gh.add("GET", "/pulls/7/reviews", [])
        self.gh.add("POST", "/git/blobs", {"sha": "4" * 40}, status=201)
        self.gh.add("GET", f"/git/commits/{MASTER}", {"tree": {"sha": "5" * 40}})
        self.gh.add("POST", "/git/trees", {"sha": "6" * 40}, status=201)
        self.gh.add("POST", "/git/commits", {"sha": "7" * 40}, status=201)
        self.gh.add("POST", "/git/refs", {}, status=201)
        self.gh.add("PATCH", "/git/refs/heads/maint/updates", {})
        self.gh.add("POST", "/pulls", {"number": 8, "head": {"sha": "7" * 40}}, status=201)
        self.gh.add("PATCH", "/pulls/7", {})
        self.gh.add("POST", "/pulls/8/requested_reviewers", {}, status=201)
        self.gh.add("GET", "/git/ref/heads/master", {"object": {"sha": MASTER}})
        self.plan = {"action": "write", "master": MASTER, "title": updates.TITLE, "body": "body\n", "branch_head": None,
                     "message": "message\n", "files": [{"path": "docker-compose.yml", "mode": "100644", "content": "x\n"}]}

    def writes(self):
        return [(c[0], c[1], c[3]) for c in self.gh.calls if c[0] != "GET"]

    def test_new_branch_and_pull_request(self):
        self.assertEqual(updates.apply(self.gh.github(), self.plan, ["lynn", "niklas"]), "opened #8")
        self.assertEqual(self.writes(), [
            ("POST", "/git/blobs", {"content": "eAo=", "encoding": "base64"}),
            ("POST", "/git/trees", {"base_tree": "5" * 40, "tree": [
                {"path": "docker-compose.yml", "mode": "100644", "type": "blob", "sha": "4" * 40}]}),
            ("POST", "/git/commits", {"message": "message\n", "tree": "6" * 40, "parents": [MASTER]}),
            ("POST", "/git/refs", {"ref": "refs/heads/maint/updates", "sha": "7" * 40}),
            ("POST", "/pulls", {"title": updates.TITLE, "head": "maint/updates", "base": "master", "body": "body\n"}),
            ("POST", "/pulls/8/requested_reviewers", {"reviewers": ["lynn", "niklas"]})])

    def test_branch_is_moved_and_the_pull_request_updated(self):
        self.gh.add("GET", "/pulls", [bot_pull()])
        self.gh.add("GET", "/git/ref/heads/maint/updates", {"object": {"sha": HEAD}})
        self.assertEqual(updates.apply(self.gh.github(), dict(self.plan, branch_head=HEAD)), "updated #7")
        self.assertEqual(self.writes()[3:], [
            ("PATCH", "/git/refs/heads/maint/updates", {"sha": "7" * 40, "force": True}),
            ("PATCH", "/pulls/7", {"title": updates.TITLE, "body": "body\n"})])

    def test_branch_changed_after_the_check(self):
        self.gh.add("GET", "/git/ref/heads/maint/updates", {"object": {"sha": HEAD}})
        self.assertIn("changed after the check", updates.apply(self.gh.github(), self.plan))
        self.assertEqual(self.writes(), [])

    def test_approval_after_the_check_stops_everything(self):
        self.gh.add("GET", "/pulls", [bot_pull()])
        self.gh.add("GET", "/pulls/7/reviews", [review("lynn", "APPROVED", HEAD)])
        self.gh.add("GET", "/collaborators/lynn/permission", {"role_name": "maintain"})
        for action in ("write", "body", "close"):
            self.assertEqual(updates.apply(self.gh.github(), dict(self.plan, action=action)),
                             "#7 is left alone: approved by lynn")
        self.assertEqual(self.writes(), [])

    def test_plans_for_an_older_master_change_nothing(self):
        self.gh.add("GET", "/git/ref/heads/master", {"object": {"sha": PARENT}})
        for action in ("write", "open", "body", "close", "move"):
            self.assertEqual(updates.apply(self.gh.github(), dict(self.plan, action=action)),
                             "master moved after the check, the next run takes care of it")
        self.assertEqual([c[1] for c in self.gh.calls], ["/git/ref/heads/master"] * 5)

    def test_open_only_over_the_push_of_the_bot_the_check_saw(self):
        plan = dict(self.plan, action="open", branch_head=HEAD, files=None)
        self.gh.add("GET", "/git/ref/heads/maint/updates", {"object": {"sha": HEAD}})
        self.gh.add("POST", "/pulls", {"number": 8, "head": {"sha": HEAD}}, status=201)
        for push, head in (("helper", HEAD), (BOT_LOGIN, PARENT)):
            pushed(self.gh, login=push, sha=head)
            self.assertEqual(updates.apply(self.gh.github(), plan), "maint/updates changed after the check, the next "
                                                                    "run takes care of it")
        self.assertEqual(updates.apply(self.gh.github(), dict(plan, branch_head=None)), "maint/updates changed after "
                                                                                       "the check, the next run takes "
                                                                                       "care of it")
        self.assertEqual(self.writes(), [])
        pushed(self.gh)
        self.gh.add("GET", "/git/ref/heads/maint/updates", {"object": {"sha": PARENT}})
        self.assertIn("changed after the check", updates.apply(self.gh.github(), plan))
        self.assertEqual(self.writes(), [])
        self.gh.add("GET", "/git/ref/heads/maint/updates", {"object": {"sha": HEAD}})
        self.assertEqual(updates.apply(self.gh.github(), plan), "opened #8")
        self.assertEqual(self.writes(), [("POST", "/pulls", {"title": updates.TITLE, "head": "maint/updates",
                                                             "base": "master", "body": "body\n"})])

    def test_new_pull_request_over_another_head_is_closed_again(self):
        self.gh.add("POST", "/pulls", {"number": 8, "head": {"sha": PARENT}}, status=201)
        self.gh.add("PATCH", "/pulls/8", {})
        self.gh.add("POST", "/issues/8/comments", {}, status=201)
        with self.assertRaisesRegex(updates.Error, "#8 got another head than 777777777777, it is closed"):
            updates.apply(self.gh.github(), self.plan, ["lynn"])
        self.assertEqual(self.writes()[-3:], [
            ("POST", "/pulls", {"title": updates.TITLE, "head": "maint/updates", "base": "master", "body": "body\n"}),
            ("PATCH", "/pulls/8", {"state": "closed"}),
            ("POST", "/issues/8/comments", {"body": "maint/updates changed while the bot opened this pull request, "
                                                    "it is closed."})])

    def test_description_only_for_the_head_the_check_saw(self):
        self.gh.add("GET", "/pulls", [bot_pull()])
        self.gh.add("GET", "/git/ref/heads/maint/updates", {"object": {"sha": HEAD}})
        plan = dict(self.plan, action="body", branch_head=HEAD, files=None)
        self.assertEqual(updates.apply(self.gh.github(), plan), "updated #7")
        self.gh.add("GET", "/pulls", [dict(bot_pull(), head=dict(bot_pull()["head"], sha=PARENT))])
        self.gh.add("GET", "/git/ref/heads/maint/updates", {"object": {"sha": PARENT}})
        pushed(self.gh, sha=PARENT)
        self.assertIn("changed after the check", updates.apply(self.gh.github(), plan))
        self.assertEqual(self.writes(), [("PATCH", "/pulls/7", {"title": updates.TITLE, "body": "body\n"})])

    def test_close(self):
        self.gh.add("GET", "/pulls", [bot_pull()])
        self.gh.add("POST", "/issues/7/comments", {}, status=201)
        self.gh.add("DELETE", "/git/refs/heads/maint/updates", None, status=204)
        plan = {"action": "close", "master": MASTER, "comment": "Nothing left.", "pull": 7, "pull_head": HEAD}
        for changes in ({"pull": 8}, {"pull_head": PARENT}, {"pull": None}):
            self.assertEqual(updates.apply(self.gh.github(), dict(plan, **changes)),
                             "#7 changed after the check, the next run takes care of it")
        self.assertEqual(self.writes(), [])
        self.assertEqual(updates.apply(self.gh.github(), plan), "closed #7")
        self.assertEqual(self.writes(), [("PATCH", "/pulls/7", {"state": "closed"}),
                                         ("POST", "/issues/7/comments", {"body": "Nothing left."}),
                                         ("DELETE", "/git/refs/heads/maint/updates", None)])

    def test_close_comments_only_on_a_closed_pull_request(self):
        self.gh.add("GET", "/pulls", [bot_pull()])
        self.gh.add("PATCH", "/pulls/7", {"message": "Validation Failed"}, status=422)
        plan = {"action": "close", "master": MASTER, "comment": "Nothing left.", "pull": 7, "pull_head": HEAD}
        with self.assertRaises(updates.Error):
            updates.apply(self.gh.github(), plan)
        self.assertEqual(self.writes(), [("PATCH", "/pulls/7", {"state": "closed"})])
        self.gh.add("PATCH", "/pulls/7", {})
        self.gh.add("POST", "/issues/7/comments", {"message": "Validation Failed"}, status=422)
        self.gh.add("DELETE", "/git/refs/heads/maint/updates", None, status=204)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(updates.apply(self.gh.github(), plan), "closed #7")
        self.assertEqual(self.writes()[-1], ("DELETE", "/git/refs/heads/maint/updates", None))

    def move_plan(self, **changes):
        plan = {"action": "move", "master": MASTER, "pull": 7, "pull_head": HEAD, "staging": PARENT, "target": None,
                "branch_head": None, "items": [{"image": "mariadb"}], "title": updates.STAGING_TITLE, "body": "body\n",
                "message": "message\n",
                "files": [{"path": "docker-compose.yml", "mode": "100644", "content": "x\n"}]}
        plan.update(changes)
        self.gh.add("GET", f"/git/commits/{PARENT}", {"tree": {"sha": "5" * 40}})
        self.gh.add("POST", "/issues/7/comments", {}, status=201)
        self.gh.add("DELETE", "/git/refs/heads/maint/updates", None, status=204)
        return plan

    def closed(self, comment):
        comment += (" The bot leaves these versions out for master until then. "
                    "Remove the label `staging` here to get them back.")
        return [("PATCH", "/pulls/7", {"state": "closed"}), ("POST", "/issues/7/comments", {"body": comment}),
                ("DELETE", "/git/refs/heads/maint/updates", None)]

    def test_move_to_a_new_pull_request_against_staging(self):
        self.gh.add("GET", "/pulls", [bot_pull(labels=["staging"])])
        self.assertEqual(updates.apply(self.gh.github(), self.move_plan(), ["lynn"]), "moved #7 to #8")
        self.assertEqual(self.writes()[2:], [
            ("POST", "/git/commits", {"message": "message\n", "tree": "6" * 40, "parents": [PARENT]}),
            ("POST", "/git/refs", {"ref": "refs/heads/maint/updates-staging", "sha": "7" * 40}),
            ("POST", "/pulls", {"title": updates.STAGING_TITLE, "head": "maint/updates-staging", "base": "staging",
                                "body": "body\n"}),
            ("POST", "/pulls/8/requested_reviewers", {"reviewers": ["lynn"]})]
            + self.closed("Moved to staging: #8, the updates come with the next release."))

    def test_move_into_the_open_pull_request_against_staging(self):
        self.gh.add("GET", "/pulls", [bot_pull(labels=["staging"]), staging_pull()])
        pushed(self.gh, updates.STAGING_BRANCH, TARGET_HEAD)
        self.gh.add("GET", "/git/ref/heads/maint/updates-staging", {"object": {"sha": TARGET_HEAD}})
        self.gh.add("PATCH", "/git/refs/heads/maint/updates-staging", {})
        self.gh.add("PATCH", "/pulls/9", {})
        plan = self.move_plan(target=9, branch_head=TARGET_HEAD)
        self.assertEqual(updates.apply(self.gh.github(), plan), "moved #7 to #9")
        self.assertEqual(self.writes()[3:], [
            ("PATCH", "/git/refs/heads/maint/updates-staging", {"sha": "7" * 40, "force": True}),
            ("PATCH", "/pulls/9", {"title": updates.STAGING_TITLE, "body": "body\n"})]
            + self.closed("Moved to staging: #9, the updates come with the next release."))
        self.gh.calls.clear()
        self.assertEqual(updates.apply(self.gh.github(), dict(plan, files=[])), "moved #7 to #9")
        self.assertEqual(self.writes()[0], ("PATCH", "/pulls/9", {"title": updates.STAGING_TITLE, "body": "body\n"}))

    def test_move_opens_only_over_the_push_of_the_bot(self):
        self.gh.add("GET", "/pulls", [bot_pull(labels=["staging"])])
        self.gh.add("GET", "/git/ref/heads/maint/updates-staging", {"object": {"sha": TARGET_HEAD}})
        self.gh.add("POST", "/pulls", {"number": 8, "head": {"sha": TARGET_HEAD}}, status=201)
        plan = self.move_plan(branch_head=TARGET_HEAD, files=[])
        pushed(self.gh, updates.STAGING_BRANCH, TARGET_HEAD, login="helper")
        self.assertEqual(updates.apply(self.gh.github(), plan), "maint/updates-staging changed after the check, the "
                                                                "next run takes care of it")
        self.assertEqual(self.writes(), [])
        pushed(self.gh, updates.STAGING_BRANCH, TARGET_HEAD)
        self.assertEqual(updates.apply(self.gh.github(), plan), "moved #7 to #8")
        self.assertEqual(self.writes()[0], ("POST", "/pulls", {"title": updates.STAGING_TITLE,
                                                               "head": "maint/updates-staging", "base": "staging",
                                                               "body": "body\n"}))

    def test_move_without_updates_only_closes(self):
        self.gh.add("GET", "/pulls", [bot_pull(labels=["staging"])])
        plan = self.move_plan(items=[], files=[])
        self.assertEqual(updates.apply(self.gh.github(), plan), "closed #7")
        self.assertEqual(self.writes(), self.closed("Staging has the updates of this pull request already, builds "
                                                    "these images anew or uses other versions, they come with the "
                                                    "next release."))

    def test_move_stops_when_something_changed_after_the_check(self):
        plan = self.move_plan()
        for pulls in ([bot_pull()], [bot_pull(labels=["staging"]), staging_pull()],
                      [dict(bot_pull(labels=["staging"]), head=dict(bot_pull()["head"], sha=PARENT))]):
            self.gh.add("GET", "/pulls", pulls)
            pushed(self.gh, sha=pulls[0]["head"]["sha"])
            self.assertIn("changed after the check", updates.apply(self.gh.github(), plan))
        pushed(self.gh)
        self.gh.add("GET", "/pulls", [bot_pull(labels=["staging", "hold"])])
        self.assertEqual(updates.apply(self.gh.github(), plan), "#7 is left alone: label hold")
        self.gh.add("GET", "/pulls", [bot_pull(labels=["staging"])])
        self.gh.add("GET", "/git/ref/heads/maint/updates-staging", {"object": {"sha": TARGET_HEAD}})
        self.assertIn("changed after the check", updates.apply(self.gh.github(), plan))
        self.assertEqual(self.writes(), [])
        self.assertIn("the next run moves it", updates.apply(self.gh.github(), self.plan))
        self.assertEqual(self.writes(), [])

    def test_unexpected_move_plans_write_nothing(self):
        self.gh.add("GET", "/pulls", [bot_pull(labels=["staging"])])
        for changes in ({"title": updates.TITLE}, {"staging": "staging"}, {"items": None}, {"body": None},
                        {"files": [{"path": ".github/workflows/x.yml", "mode": "100644", "content": "x"}]}):
            with self.assertRaises((updates.Error, images.Error)):
                updates.apply(self.gh.github(), self.move_plan(**changes))
        self.assertEqual(self.writes(), [])

    def test_unexpected_plans_write_nothing(self):
        for changes in ({"files": [{"path": ".github/workflows/x.yml", "mode": "100644", "content": "x"}]},
                        {"files": [{"path": "docker-compose.yml", "mode": "120000", "content": "x"}]},
                        {"files": []}, {"title": "Other"}, {"master": "main"}):
            with self.assertRaises((updates.Error, images.Error)):
                updates.apply(self.gh.github(), dict(self.plan, **changes))
        self.assertEqual(self.writes(), [])
        self.assertEqual(updates.apply(self.gh.github(), {"action": "none"}), "nothing to do")


class MainTest(unittest.TestCase):
    def test_state_is_kept_when_collect_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = updates.new_state()
            state["lookups"]["hub library/nginx 1.30."] = ["1.30.8-alpine"]
            check = os.path.join(tmp, "check.json")
            updates.write_json(check, {"master": MASTER, "images": {}, "probe": [], "state": state, "state_hash": ""})
            output, saved, plan = (os.path.join(tmp, name) for name in ("output", "state.json", "plan.json"))
            env = {"GITHUB_OUTPUT": output, "GITHUB_REPOSITORY": REPO, "GITHUB_STEP_SUMMARY": ""}
            with mock.patch.dict(os.environ, env), contextlib.redirect_stderr(io.StringIO()), \
                    mock.patch.object(updates, "collect", side_effect=updates.Error("GitHub answered 502")):
                code = updates.main(["collect", "--check", check, "--probes", tmp, "--staging", tmp, "--state", saved,
                                     "--plan", plan])
            self.assertEqual(code, 1)
            self.assertEqual(updates.load_state(saved, NOW), state)
            with open(output) as f:
                self.assertEqual(f.read(), "state=changed\n")
            self.assertFalse(os.path.exists(plan))

    def test_collect_seals_the_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            check = os.path.join(tmp, "check.json")
            updates.write_json(check, {"master": MASTER, "images": {}, "probe": [], "state": updates.new_state(),
                                       "state_hash": ""})
            output, saved, path = (os.path.join(tmp, name) for name in ("output", "state.json", "plan.json"))
            plan = {"action": "none", "master": MASTER, "items": [], "title": updates.TITLE, "body": "",
                    "reason": "nothing to update"}
            env = {"GITHUB_OUTPUT": output, "GITHUB_REPOSITORY": REPO, "GITHUB_STEP_SUMMARY": ""}
            with mock.patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()), \
                    mock.patch.object(updates, "collect", return_value=plan):
                code = updates.main(["collect", "--check", check, "--probes", tmp, "--staging", tmp, "--state", saved,
                                     "--plan", path])
            self.assertEqual(code, 0)
            with open(output) as f:
                outputs = dict(line.split("=", 1) for line in f.read().splitlines())
            self.assertEqual(images.read_sealed(path, outputs["digest"]), plan)

    def test_apply_takes_only_the_sealed_plan_for_the_checkout(self):
        repo = Repo()
        self.addCleanup(repo.cleanup)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = os.path.join(tmp.name, "plan.json")

        def apply(plan, digest=None, bot=BOT_LOGIN):
            updates.write_json(path, plan)
            with open(path, "rb") as f:
                digest = digest or "sha256:" + hashlib.sha256(f.read()).hexdigest()
            env = {"GITHUB_REPOSITORY": REPO, "GITHUB_STEP_SUMMARY": "", "MAINT_BOT_LOGIN": bot}
            with mock.patch.dict(os.environ, env), mock.patch("os.getcwd", return_value=repo.root), \
                    contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return updates.main(["apply", "--plan", path, "--digest", digest])

        plan = {"action": "none", "master": repo.head}
        self.assertEqual(apply(plan), 0)
        self.assertEqual(apply(plan, digest=D1), 1)
        self.assertEqual(apply(dict(plan, master=MASTER)), 1)
        self.assertEqual(apply(plan, bot=""), 1)


if __name__ == "__main__":
    unittest.main()
