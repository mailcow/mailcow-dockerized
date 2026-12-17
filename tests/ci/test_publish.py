import contextlib
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "helper-scripts", "ci"))
import publish  # noqa: E402

REPO = "mailcow/mailcow-dockerized"
HEAD = "a" * 40
OLD = "b" * 40
MASTER = "d" * 40
DIGEST = "sha256:" + "c" * 64
LIST = "sha256:" + "e" * 64
BOT_LOGIN = "mailcow-maintenance[bot]"
CI_TREES = {".github": "1" * 40, "helper-scripts/ci": "2" * 40, "helper-scripts/dev_tests": "3" * 40, "tests/ci": "4" * 40}


class Response(io.BytesIO):
    def __init__(self, status, data, link=""):
        super().__init__(json.dumps(data).encode() if data is not None else b"")
        self.status = status
        self.headers = {"Link": link}


class FakeGitHub:
    """Routes (method, path) to answers and records every request."""

    def __init__(self):
        self.routes = {}
        self.calls = []

    def add(self, method, path, data, status=200, link=""):
        self.routes[(method, path)] = (status, data, link)

    def opener(self, request, timeout):
        url = urllib.parse.urlsplit(request.full_url)
        path = url.path.replace(f"/repos/{REPO}", "", 1)
        body = json.loads(request.data) if request.data else None
        self.calls.append((request.get_method(), path, url.query, body, request.get_header("Authorization")))
        key = (request.get_method(), path + ("?" + url.query if (request.get_method(), path + "?" + url.query) in self.routes else ""))
        if key not in self.routes:
            key = (request.get_method(), path)
        if key not in self.routes:
            raise urllib.error.HTTPError(request.full_url, 404, "not found", {}, io.BytesIO(b'{"message": "Not Found"}'))
        status, data, link = self.routes[key]
        if status >= 400:
            raise urllib.error.HTTPError(request.full_url, status, "error", {}, io.BytesIO(json.dumps(data).encode()))
        return Response(status, data, link)

    def github(self):
        return publish.GitHub(REPO, "token", opener=self.opener, bot=BOT_LOGIN)


def pull(number=12, sha=HEAD, ref="maint/nginx", labels=(), draft=False, repo=REPO):
    return {
        "number": number, "state": "open", "draft": draft, "title": "[Nginx] Update to 1.30.8",
        "base": {"ref": "master"},
        "head": {"sha": sha, "ref": ref, "repo": {"full_name": repo}},
        "labels": [{"name": name} for name in labels],
    }


def ci_run(id=102, created="2026-12-14T11:00:00Z", conclusion="success", sha=HEAD, branch="maint/nginx", **changes):
    return dict({"id": id, "created_at": created, "status": "completed", "conclusion": conclusion, "event": "push",
                 "head_sha": sha, "head_branch": branch, "head_repository": {"full_name": REPO},
                 "path": ".github/workflows/maintenance_ci.yml"}, **changes)


def ci_jobs(digest=LIST, attempt=1, images="success", stack="success"):
    return {"jobs": [{"name": "plan", "conclusion": "success", "run_attempt": 1},
                     {"name": "build nginx amd64", "conclusion": "success", "run_attempt": 1},
                     {"name": "images", "conclusion": images, "run_attempt": attempt,
                      "completed_at": "2026-12-14T11:20:05Z"},
                     {"name": f"stack {digest}", "conclusion": stack, "run_attempt": 2}]}


def artifacts(created="2026-12-14T11:20:01Z", *others):
    return {"total_count": 1 + len(others), "artifacts": [{"name": "images", "created_at": created}, *others]}


def add_ci_trees(gh, commit, trees=None):
    """Git trees of publish.CI_PATHS at a commit, None leaves a folder out."""
    trees = dict(CI_TREES, **(trees or {}))
    root, helpers, tests = (hashlib.sha1(f"{name} {commit}".encode()).hexdigest() for name in ("root", "helpers", "tests"))

    def entries(**names):
        return {"tree": [{"path": name, "type": "tree", "sha": sha} for name, sha in names.items() if sha]
                + [{"path": "README.md", "type": "blob", "sha": "f" * 40}]}

    gh.add("GET", f"/git/commits/{commit}", {"sha": commit, "tree": {"sha": root}})
    gh.add("GET", f"/git/trees/{root}", entries(**{".github": trees[".github"], "helper-scripts": helpers, "tests": tests}))
    gh.add("GET", f"/git/trees/{helpers}", entries(ci=trees["helper-scripts/ci"], dev_tests=trees["helper-scripts/dev_tests"]))
    gh.add("GET", f"/git/trees/{tests}", entries(ci=trees["tests/ci"], php="5" * 40))


def review(login, state, commit=HEAD):
    return {"user": {"login": login}, "state": state, "commit_id": commit}


def handover_comment(sha=HEAD, login=BOT_LOGIN, updated="2026-12-14T12:00:00Z"):
    return {"user": {"login": login, "type": "Bot" if login.endswith("[bot]") else "User"},
            "body": publish.HANDOVER_MARK.format(sha=sha) + "\nDone.", "created_at": "2026-12-14T12:00:00Z",
            "updated_at": updated}


class CheckTest(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.gh.add("GET", "/pulls", [pull()])
        self.gh.add("GET", "/pulls/12", dict(pull(), mergeable=True))
        self.gh.add("GET", "/pulls/12/files", [{"filename": "docker-compose.yml"}, {"filename": "data/Dockerfiles/nginx/Dockerfile"}])
        self.gh.add("GET", "/git/ref/heads/master", {"ref": "refs/heads/master", "object": {"sha": MASTER}})
        for commit in (MASTER, HEAD, OLD):
            add_ci_trees(self.gh, commit)
        self.gh.add("GET", "/actions/workflows/maintenance_ci.yml/runs", {"workflow_runs": [
            ci_run(id=101, created="2026-12-14T10:00:00Z", conclusion="failure"), ci_run(),
            ci_run(id=202, sha=OLD, branch="maint/updates"),
        ]})
        self.gh.add("GET", "/actions/runs/102/jobs", ci_jobs())
        self.gh.add("GET", "/actions/runs/202/jobs", ci_jobs())
        self.gh.add("GET", "/actions/runs/102/artifacts", artifacts())
        self.gh.add("GET", "/actions/runs/202/artifacts", artifacts())
        self.gh.add("GET", "/pulls/12/reviews", [review("lynn", "APPROVED")])
        for login, role in (("lynn", "admin"), ("niklas", "maintain"), ("helper", "write")):
            self.gh.add("GET", f"/collaborators/{login}/permission", {"role_name": role})
        self.gh.add("GET", "/issues/12/comments", [])
        for number in (9, 12, 15):
            self.gh.add("GET", f"/issues/{number}/timeline", [{"event": "labeled"}, {"event": "reviewed"}])

    def run_check(self, auto_merge=False):
        check = publish.Check(self.gh.github(), auto_merge=auto_merge)
        return check.run(), check.reason

    def test_ready_with_approval_of_a_maintainer_on_the_head(self):
        outputs, reason = self.run_check()
        self.assertEqual(outputs, {"ready": "true", "pr": "12", "head": HEAD, "run_id": "102", "images_digest": LIST})
        self.assertEqual(reason, "#12: approved by lynn")
        get_pulls = [c for c in self.gh.calls if c[1] == "/pulls"][0]
        self.assertEqual(urllib.parse.parse_qs(get_pulls[2]),
                         {"state": ["open"], "base": ["master"], "per_page": ["100"]})
        get_runs = [c for c in self.gh.calls if c[1] == "/actions/workflows/maintenance_ci.yml/runs"][0]
        self.assertEqual(urllib.parse.parse_qs(get_runs[2]),
                         {"event": ["push"], "branch": ["maint/nginx"], "head_sha": [HEAD]})
        get_jobs = [c for c in self.gh.calls if c[1] == "/actions/runs/102/jobs"][0]
        self.assertEqual(urllib.parse.parse_qs(get_jobs[2]), {"filter": ["latest"], "per_page": ["100"]})
        get_artifacts = [c for c in self.gh.calls if c[1] == "/actions/runs/102/artifacts"][0]
        self.assertEqual(urllib.parse.parse_qs(get_artifacts[2]), {"name": ["images"], "per_page": ["100"]})

    def test_every_open_maintenance_pull_request_counts(self):
        older = pull(number=9, sha=OLD, ref="maint/updates")
        self.gh.add("GET", "/pulls", [pull(), dict(older, draft=True)])
        outputs, reason = self.run_check()
        self.assertEqual((outputs["pr"], reason), ("12", "#12: approved by lynn"))
        self.gh.add("GET", "/pulls/12/reviews", [review("niklas", "CHANGES_REQUESTED")])
        outputs, reason = self.run_check()
        self.assertEqual((outputs, reason), ({"ready": "false"}, "#9: is a draft; #12: changes requested by niklas"))
        self.gh.add("GET", "/pulls", [pull(), older])
        self.gh.add("GET", "/pulls/9", dict(older, mergeable=True))
        self.gh.add("GET", "/pulls/9/files", [{"filename": "docker-compose.yml"}])
        self.gh.add("GET", "/pulls/9/reviews", [review("lynn", "APPROVED", OLD)])
        self.gh.add("GET", "/issues/9/comments", [])
        outputs, reason = self.run_check()
        self.assertEqual((outputs["pr"], outputs["head"], outputs["run_id"], reason), ("9", OLD, "202", "#9: approved by lynn"))

    def test_trees_of_master_are_read_once(self):
        older = pull(number=9, sha=OLD, ref="maint/updates")
        self.gh.add("GET", "/pulls", [pull(), older])
        self.gh.add("GET", "/pulls/9", dict(older, mergeable=True))
        self.gh.add("GET", "/pulls/9/files", [{"filename": "docker-compose.yml"}])
        self.gh.add("GET", "/pulls/9/reviews", [])
        outputs, reason = self.run_check()
        self.assertEqual((outputs["pr"], reason), ("12", "#12: approved by lynn"))
        paths = [c[1] for c in self.gh.calls]
        self.assertEqual((paths.count("/git/ref/heads/master"), paths.count(f"/git/commits/{MASTER}")), (1, 1))

    def test_approval_has_to_be_on_the_head_and_of_a_maintainer(self):
        for reviews in ([review("lynn", "APPROVED", OLD)], [review("helper", "APPROVED")], [],
                        [review("lynn", "APPROVED"), review("lynn", "DISMISSED")]):
            self.gh.add("GET", "/pulls/12/reviews", reviews)
            outputs, reason = self.run_check()
            self.assertEqual(outputs, {"ready": "false"}, reviews)
            self.assertIn("no approval", reason)

    def test_label_staging_is_never_published(self):
        self.gh.add("GET", "/pulls", [pull(labels=["staging"])])
        outputs, reason = self.run_check()
        self.assertEqual((outputs, reason), ({"ready": "false"}, "#12: has the label staging, it goes to staging"))

    def test_handed_over_pull_requests_wait_for_a_maintainer(self):
        self.gh.add("GET", "/issues/12/comments", [handover_comment()])
        outputs, reason = self.run_check()
        self.assertEqual((outputs, reason), ({"ready": "false"}, f"#12: images of {HEAD[:12]} are published, a maintainer merges it"))
        later = pull(number=15, sha=OLD, ref="maint/updates")
        self.gh.add("GET", "/pulls", [pull(), later])
        self.gh.add("GET", "/pulls/15", dict(later, mergeable=True))
        self.gh.add("GET", "/pulls/15/files", [{"filename": "docker-compose.yml"}])
        self.gh.add("GET", "/pulls/15/reviews", [review("niklas", "APPROVED", OLD)])
        self.gh.add("GET", "/issues/15/comments", [])
        outputs, reason = self.run_check()
        self.assertEqual((outputs["pr"], reason), ("15", "#15: approved by niklas"))

    def test_only_a_handover_of_the_app_for_the_head_counts(self):
        for comments in ([handover_comment(sha=OLD)], [handover_comment(login="lynn")],
                         [handover_comment(login="github-actions[bot]")],
                         [handover_comment(updated="2026-12-14T12:05:00Z")], [handover_comment(updated=None)],
                         [dict(handover_comment(sha=OLD), body=publish.HANDOVER_MARK.format(sha=OLD) + "\n    - Fix "
                               + publish.HANDOVER_MARK.format(sha=HEAD) + " (#12)\n")]):
            self.gh.add("GET", "/issues/12/comments", comments)
            self.assertEqual(self.run_check()[0]["ready"], "true", comments)
        self.gh.add("GET", "/issues/12/comments", [handover_comment()])
        check = publish.Check(publish.GitHub(REPO, "token", opener=self.gh.opener))
        self.assertEqual(check.run()["ready"], "true")

    def test_another_base_branch_before_needs_a_new_pull_request(self):
        for event in ("base_ref_changed", "automatic_base_change_succeeded", "automatic_base_change_failed"):
            self.gh.add("GET", "/issues/12/timeline", [{"event": "reviewed"}, {"event": event}])
            outputs, reason = self.run_check()
            self.assertEqual((outputs, reason), ({"ready": "false"}, "#12: had another base branch, approvals only "
                                                                     "count in a new pull request"))

    def test_approvals_count_only_after_the_last_reopen(self):
        self.gh.add("GET", "/issues/12/timeline", [
            {"event": "reviewed"}, {"event": "closed", "created_at": "2026-12-14T12:00:00Z"},
            {"event": "reopened", "created_at": "2026-12-14T12:10:00Z"},
            {"event": "reopened", "created_at": "2026-12-14T12:30:00Z"}])
        for submitted in ("2026-12-14T11:00:00Z", "2026-12-14T12:20:00Z"):
            self.gh.add("GET", "/pulls/12/reviews", [dict(review("lynn", "APPROVED"), submitted_at=submitted)])
            outputs, reason = self.run_check()
            self.assertEqual((outputs["ready"], reason), ("false", f"#12: no approval of a maintainer for {HEAD[:12]}"))
        self.gh.add("GET", "/pulls/12/reviews", [dict(review("lynn", "APPROVED"), submitted_at="2026-12-14T12:40:00Z")])
        self.assertEqual(self.run_check()[0]["ready"], "true")

    def test_recheck_before_the_copy_and_the_merge(self):
        gh = self.gh.github()
        publish.recheck(gh, "12", HEAD, LIST)
        self.gh.add("GET", "/issues/12/comments", [handover_comment()])
        with self.assertRaisesRegex(publish.Error, f"#12 is not ready any more: images of {HEAD[:12]} are published"):
            publish.recheck(gh, "12", HEAD, LIST)
        publish.recheck(gh, "12", HEAD, LIST, auto_merge=True)
        for head, digest in ((OLD, LIST), (HEAD, DIGEST)):
            with self.assertRaisesRegex(publish.Error, "changed after the check"):
                publish.recheck(gh, "12", head, digest, auto_merge=True)
        for route, data, text in (
                ("/pulls/12", dict(pull(labels=["staging"]), mergeable=True), "has the label staging"),
                ("/pulls/12", dict(pull(), state="closed", mergeable=True), "is closed"),
                ("/pulls/12", dict(pull(), base={"ref": "staging"}), "is no pull request against master"),
                ("/pulls/12/reviews", [review("lynn", "APPROVED"), review("niklas", "CHANGES_REQUESTED")],
                 "changes requested by niklas"),
                ("/issues/12/timeline", [{"event": "base_ref_changed"}], "had another base branch")):
            original = self.gh.routes[("GET", route)]
            self.gh.add("GET", route, data)
            with self.assertRaisesRegex(publish.Error, f"#12 is not ready any more: {text}"):
                publish.recheck(gh, "12", HEAD, LIST, auto_merge=True)
            self.gh.routes[("GET", route)] = original

    def test_automatic_merging_ignores_the_handover(self):
        self.gh.add("GET", "/issues/12/comments", [handover_comment()])
        self.assertEqual(self.run_check(auto_merge=True)[0]["ready"], "true")
        self.assertNotIn("/issues/12/comments", [c[1] for c in self.gh.calls])

    def test_comments_do_not_reset_an_approval(self):
        self.gh.add("GET", "/pulls/12/reviews", [review("lynn", "APPROVED"), review("lynn", "COMMENTED")])
        self.assertEqual(self.run_check()[0]["ready"], "true")

    def test_changes_requested_by_a_maintainer_block(self):
        self.gh.add("GET", "/pulls/12/reviews", [review("lynn", "APPROVED"), review("niklas", "CHANGES_REQUESTED", OLD)])
        outputs, reason = self.run_check()
        self.assertEqual((outputs["ready"], reason), ("false", "#12: changes requested by niklas"))
        self.gh.add("GET", "/pulls/12/reviews", [review("lynn", "APPROVED"), review("helper", "CHANGES_REQUESTED")])
        self.assertEqual(self.run_check()[0]["ready"], "true")

    def test_ci_has_to_be_green(self):
        for runs, text in (([], "no CI run"),
                           ([ci_run(id=103, created="2026-12-14T12:00:00Z", status="in_progress", conclusion=None)],
                            "still running"),
                           ([ci_run(id=104, created="2026-12-14T12:00:00Z", conclusion="failure"), ci_run()], "failure")):
            self.gh.add("GET", "/actions/workflows/maintenance_ci.yml/runs", {"workflow_runs": runs})
            outputs, reason = self.run_check()
            self.assertEqual(outputs["ready"], "false")
            self.assertIn(text, reason)

    def test_only_the_push_of_the_head_to_its_branch_counts(self):
        others = [ci_run(id=110, event="pull_request"), ci_run(id=111, branch="maint/other"),
                  ci_run(id=112, head_repository={"full_name": "someone/fork"}), ci_run(id=113, head_repository=None),
                  ci_run(id=114, path=".github/workflows/other.yml"), ci_run(id=115, path=None), ci_run(id=116, sha=OLD)]
        self.gh.add("GET", "/actions/workflows/maintenance_ci.yml/runs", {"workflow_runs": others})
        outputs, reason = self.run_check()
        self.assertEqual((outputs, reason), ({"ready": "false"}, f"#12: no CI run for {HEAD[:12]}"))
        later = [dict(run, created_at="2026-12-14T12:00:00Z", conclusion="failure") for run in others]
        self.gh.add("GET", "/actions/workflows/maintenance_ci.yml/runs", {"workflow_runs": later + [ci_run()]})
        self.assertEqual(self.run_check()[0]["run_id"], "102")
        self.gh.add("GET", "/actions/workflows/maintenance_ci.yml/runs", {"workflow_runs": [
            ci_run(path=".github/workflows/maintenance_ci.yml@refs/heads/maint/nginx")]})
        self.assertEqual(self.run_check()[0]["ready"], "true")

    def test_ci_files_have_to_be_those_of_master(self):
        for trees, text in (({".github": "6" * 40}, ".github"),
                            ({"helper-scripts/dev_tests": "6" * 40, "tests/ci": None}, "helper-scripts/dev_tests, tests/ci")):
            add_ci_trees(self.gh, HEAD, trees)
            outputs, reason = self.run_check()
            self.assertEqual((outputs, reason), ({"ready": "false"}, f"#12: {text} not as on master, update the branch"))
        add_ci_trees(self.gh, HEAD)
        add_ci_trees(self.gh, MASTER, {"helper-scripts/ci": "6" * 40})
        self.assertIn("helper-scripts/ci not as on master", self.run_check()[1])
        add_ci_trees(self.gh, MASTER, {"tests/ci": None})
        add_ci_trees(self.gh, HEAD, {"tests/ci": None})
        self.assertEqual(self.run_check()[0]["ready"], "true")

    def test_image_list_has_to_be_sealed_in_the_first_attempt(self):
        for jobs, text in ((ci_jobs(attempt=2), "re-run"),
                           (ci_jobs(images="failure"), "no tested image list"),
                           (ci_jobs(stack="failure"), "no tested image list"),
                           (ci_jobs(digest=""), "no tested image list"),
                           (ci_jobs(digest="sha256:" + "E" * 64), "no tested image list"),
                           (ci_jobs(digest=LIST + " "), "no tested image list"),
                           ({"jobs": ci_jobs()["jobs"] + [{"name": f"stack {DIGEST}", "conclusion": "success"}]},
                            "no tested image list"),
                           ({"jobs": ci_jobs()["jobs"] + [{"name": "images", "conclusion": "success", "run_attempt": 1}]},
                            "no tested image list"),
                           ({"jobs": [job for job in ci_jobs()["jobs"] if job["name"] != "images"]}, "no tested image list")):
            self.gh.add("GET", "/actions/runs/102/jobs", jobs)
            outputs, reason = self.run_check()
            self.assertEqual(outputs, {"ready": "false"}, jobs)
            self.assertIn(text, reason)

    def test_image_list_has_to_come_from_the_job_images(self):
        self.gh.add("GET", "/actions/runs/102/artifacts", artifacts("2026-12-14T11:20:05Z"))
        self.assertEqual(self.run_check()[0]["ready"], "true")
        later = {"name": "images", "created_at": "2026-12-14T11:20:01Z"}
        for found in (artifacts("2026-12-14T11:20:06Z"), artifacts("2026-12-14T11:20:01Z", later),
                      {"artifacts": []}, {"artifacts": [{"name": "images"}]},
                      {"artifacts": [{"name": "images", "created_at": "tomorrow"}]},
                      {"artifacts": [{"name": "image", "created_at": "2026-12-14T11:20:01Z"}]}):
            self.gh.add("GET", "/actions/runs/102/artifacts", found)
            outputs, reason = self.run_check()
            self.assertEqual((outputs, reason), ({"ready": "false"},
                                                 "#12: the image list was not uploaded by the job images"), found)
        self.gh.add("GET", "/actions/runs/102/artifacts", artifacts())
        jobs = ci_jobs()
        del jobs["jobs"][2]["completed_at"]
        self.gh.add("GET", "/actions/runs/102/jobs", jobs)
        self.assertEqual(self.run_check()[0]["ready"], "false")

    def test_conflicts_stop_before_anything_is_copied(self):
        self.gh.add("GET", "/pulls/12", dict(pull(), mergeable=False))
        outputs, reason = self.run_check()
        self.assertEqual(outputs, {"ready": "false"})
        self.assertIn("conflicts", reason)
        self.gh.add("GET", "/pulls/12", dict(pull(), mergeable=None))
        self.assertEqual(self.run_check()[0]["ready"], "true")

    def test_protected_paths_go_through_staging(self):
        for files in ([{"filename": ".github/workflows/maintenance_ci.yml"}],
                      [{"filename": "helper-scripts/ci/images.py"}],
                      [{"filename": "helper-scripts/dev_tests/run_php_unit_tests.sh"}],
                      [{"filename": "tests/ci/test_publish.py"}],
                      [{"filename": "docs/x.md", "previous_filename": ".github/renovate.json"}]):
            self.gh.add("GET", "/pulls/12/files", files)
            outputs, reason = self.run_check()
            self.assertEqual(outputs["ready"], "false")
            self.assertIn("through staging", reason)

    def test_file_names_stay_on_one_line(self):
        self.gh.add("GET", "/pulls/12/files", [{"filename": ".github/x\n::set-output name=ready::true\u202e"}])
        outputs, reason = self.run_check()
        self.assertEqual((outputs, reason), ({"ready": "false"}, "#12: changes .github/x?::set-output name=ready::true?, "
                                                                 "such changes go through staging"))

    def test_one_broken_pull_request_does_not_stop_the_others(self):
        older = pull(number=9, sha=OLD, ref="maint/updates")
        self.gh.add("GET", "/pulls", [pull(), older])
        self.gh.add("GET", "/pulls/9", dict(older, mergeable=True))
        self.gh.add("GET", "/pulls/9/files", {"message": "Server Error"}, status=502)
        outputs, reason = self.run_check()
        self.assertEqual(outputs["pr"], "12")
        self.gh.add("GET", "/pulls", [pull(), older])
        self.gh.add("GET", "/pulls/12/reviews", [])
        outputs, reason = self.run_check()
        self.assertEqual((outputs, reason), ({"ready": "false"}, "#9: cannot be checked: GitHub answered 502 for GET "
                                             "/pulls/9/files?per_page=100: Server Error; #12: no approval of a "
                                             f"maintainer for {HEAD[:12]}"))

    def test_files_are_read_page_by_page(self):
        next_page = "https://api.github.com/repos/mailcow/mailcow-dockerized/pulls/12/files?per_page=100&page=2"
        self.gh.add("GET", "/pulls/12/files", [{"filename": "docker-compose.yml"}], link=f'<{next_page}>; rel="next"')
        self.gh.add("GET", "/pulls/12/files?per_page=100&page=2", [{"filename": ".github/x"}])
        self.assertEqual(self.run_check()[0]["ready"], "false")

    def test_pull_request_itself(self):
        for pulls, text in (([pull(sha=OLD)], "#12: got a new push during the check"),
                            ([pull(draft=True)], "#12: is a draft"),
                            ([dict(pull(), base={"ref": "staging"})], "#12: is no pull request against master")):
            self.gh.add("GET", "/pulls", pulls)
            outputs, reason = self.run_check()
            self.assertEqual((outputs, reason), ({"ready": "false"}, text))

    def test_only_maintenance_branches_of_this_repository(self):
        deleted_fork = dict(pull(), head={"sha": HEAD, "ref": "maint/nginx", "repo": None})
        for pulls in ([], [pull(ref="staging")], [pull(ref="renovate/master-component-patches")],
                      [pull(repo="someone/fork")], [deleted_fork]):
            self.gh.add("GET", "/pulls", pulls)
            self.gh.calls.clear()
            outputs, reason = self.run_check()
            self.assertEqual((outputs, reason), ({"ready": "false"}, "no open maintenance pull request against master"))
            self.assertEqual([c[1] for c in self.gh.calls], ["/pulls"])

    def test_values_from_github_are_checked(self):
        for changed, text in ((pull(sha="A" * 40), "invalid head commit"), (pull(sha=HEAD[:12]), "invalid head commit"),
                              (pull(ref="maint/x\nready=true"), "invalid head branch: 'maint/x\\nready=true'")):
            self.gh.add("GET", "/pulls", [changed])
            outputs, reason = self.run_check()
            self.assertEqual(outputs, {"ready": "false"})
            self.assertTrue(reason.startswith(f"#12: cannot be checked: {text}"), reason)
            self.assertNotIn("\n", reason)
        self.gh.add("GET", "/pulls", [dict(pull(), number="12/merge")])
        with self.assertRaises(publish.images.Error):
            self.run_check()
        self.gh.add("GET", "/pulls", [pull()])
        root = self.gh.routes[("GET", f"/git/commits/{HEAD}")][1]["tree"]["sha"]
        for path, data in (("/git/ref/heads/master", {"object": {"sha": "../x"}}),
                           (f"/git/commits/{HEAD}", {"tree": {"sha": "x" * 40}}),
                           (f"/git/trees/{root}", {"tree": [{"path": ".github", "type": "tree", "sha": "../x"}]})):
            gh = FakeGitHub()
            gh.routes = dict(self.gh.routes)
            gh.add("GET", path, data)
            check = publish.Check(gh.github())
            self.assertEqual(check.run(), {"ready": "false"})
            self.assertIn("#12: cannot be checked: invalid", check.reason)


class ImagesTest(unittest.TestCase):
    EXPECTED = [{"name": "nginx", "old": "1.30.7-1", "tag": "1.30.8-1"}, {"name": "unbound", "old": "1.26.2-1", "tag": "1.26.2-2"}]

    def test_artifact_has_to_match(self):
        artifact = [{"name": "unbound", "tag": "1.26.2-2", "digest": DIGEST}, {"name": "nginx", "tag": "1.30.8-1", "digest": DIGEST}]
        self.assertEqual([i["name"] for i in publish.check_images(self.EXPECTED, artifact)], ["nginx", "unbound"])
        self.assertEqual(publish.check_images([], []), [])

    def test_mismatches(self):
        good = {"name": "nginx", "tag": "1.30.8-1", "digest": DIGEST}
        for artifact in ([good],
                         [good, {"name": "unbound", "tag": "1.26.2-3", "digest": DIGEST}],
                         [good, {"name": "unbound", "tag": "1.26.2-2", "digest": "sha256:1"}],
                         [good, good, {"name": "unbound", "tag": "1.26.2-2", "digest": DIGEST}],
                         [good, {"name": "unbound", "tag": "1.26.2-2", "digest": DIGEST}, {"name": "dovecot", "tag": "x", "digest": DIGEST}],
                         {"nginx": good}, ["nginx"]):
            with self.assertRaises((publish.Error, publish.images.Error)):
                publish.check_images(self.EXPECTED, artifact)


class PromoteTest(unittest.TestCase):
    ITEMS = [{"name": "nginx", "tag": "1.30.8-1", "digest": DIGEST}]

    def setUp(self):
        self.commands = []
        self.digests = {}

    def run_command(self, argv, timeout):
        self.commands.append(argv)
        self.digests[argv[5]] = self.copy_result
        return self.copy_code, "output"

    def digest_of(self, image, user, password):
        return self.digests.get(image)

    def promote(self, copy_code=0, copy_result=DIGEST):
        self.copy_code, self.copy_result = copy_code, copy_result
        with contextlib.redirect_stdout(io.StringIO()):
            publish.promote(self.ITEMS, "mailcow", run=self.run_command, digest_of=self.digest_of)

    def test_copies_the_tested_digest(self):
        self.promote()
        self.assertEqual(self.commands, [["docker", "buildx", "imagetools", "create", "--tag",
                                          "ghcr.io/mailcow/nginx:1.30.8-1", f"ghcr.io/mailcow/ci@{DIGEST}"]])

    def test_same_digest_is_not_copied_again(self):
        self.digests["ghcr.io/mailcow/nginx:1.30.8-1"] = DIGEST
        self.promote()
        self.assertEqual(self.commands, [])

    def test_never_over_another_digest(self):
        self.digests["ghcr.io/mailcow/nginx:1.30.8-1"] = "sha256:" + "d" * 64
        with self.assertRaises(publish.Error):
            self.promote()
        self.assertEqual(self.commands, [])

    def test_failed_or_changed_copy(self):
        with self.assertRaises(publish.Error):
            self.promote(copy_code=1)
        self.digests.clear()
        with self.assertRaises(publish.Error):
            self.promote(copy_result="sha256:" + "e" * 64)

    def test_owner_is_checked(self):
        with self.assertRaises(publish.images.Error):
            publish.promote(self.ITEMS, "Mailcow --tag x", run=self.run_command, digest_of=self.digest_of)


class WriteTest(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.gh.add("GET", "/pulls/12", pull())
        self.gh.add("GET", "/releases/latest", {"tag_name": "2026-11b"})
        self.gh.add("GET", f"/compare/master...{OLD}", {"status": "behind"})

    def test_merge_at_the_checked_commit_and_delete_the_branch(self):
        self.gh.add("PUT", "/pulls/12/merge", {"merged": True, "sha": OLD})
        self.gh.add("DELETE", "/git/refs/heads/maint/nginx", None, status=204)
        self.assertEqual(publish.merge(self.gh.github(), "12", HEAD), OLD)
        put = [c for c in self.gh.calls if c[0] == "PUT"][0]
        self.assertEqual(put[3], {"sha": HEAD, "merge_method": "squash", "commit_title": "[Nginx] Update to 1.30.8 (#12)"})
        self.assertIn(("DELETE", "/git/refs/heads/maint/nginx"), [c[:2] for c in self.gh.calls])

    def test_branches_of_forks_stay(self):
        self.gh.add("GET", "/pulls/12", pull(repo="someone/fork"))
        self.gh.add("PUT", "/pulls/12/merge", {"merged": True, "sha": OLD})
        publish.merge(self.gh.github(), "12", HEAD)
        self.assertNotIn("DELETE", [c[0] for c in self.gh.calls])

    def test_merge_only_into_master(self):
        self.gh.add("GET", "/pulls/12", dict(pull(), base={"ref": "staging"}))
        self.gh.add("PUT", "/pulls/12/merge", {"merged": True, "sha": OLD})
        with self.assertRaisesRegex(publish.Error, "no pull request against master any more"):
            publish.merge(self.gh.github(), "12", HEAD)
        self.assertNotIn("PUT", [c[0] for c in self.gh.calls])

    def test_merge_failures(self):
        self.gh.add("PUT", "/pulls/12/merge", {"message": "Head branch was modified"}, status=409)
        with self.assertRaises(publish.Error):
            publish.merge(self.gh.github(), "12", HEAD)
        self.gh.add("PUT", "/pulls/12/merge", {"merged": False, "message": "no"})
        with self.assertRaises(publish.Error):
            publish.merge(self.gh.github(), "12", HEAD)

    def test_release(self):
        self.gh.add("POST", "/releases", {"id": 1}, status=201)
        changed = [{"image": "ghcr.io/mailcow/nginx", "old": "1.30.7-1", "new": "1.30.8-1"},
                   {"image": "mariadb", "old": "10.11.20", "new": "10.11.21"}]
        self.assertEqual(publish.release(self.gh.github(), "12", OLD, changed), "2026-11c")
        post = [c for c in self.gh.calls if c[0] == "POST"][0]
        self.assertEqual(post[3]["tag_name"], "2026-11c")
        self.assertEqual(post[3]["target_commitish"], OLD)
        self.assertEqual(post[3]["body"], "Maintenance update.\n\n- [Nginx] Update to 1.30.8 (#12)\n\nImages:\n"
                                          "- ghcr.io/mailcow/nginx: 1.30.7-1 -> 1.30.8-1\n- mariadb: 10.11.20 -> 10.11.21\n")

    def test_release_only_on_a_commit_of_master(self):
        self.gh.add("POST", "/releases", {"id": 1}, status=201)
        for status in ("identical", "behind"):
            self.gh.add("GET", f"/compare/master...{OLD}", {"status": status})
            self.assertEqual(publish.release(self.gh.github(), "12", OLD, []), "2026-11c")
        self.gh.calls.clear()
        for status in ("ahead", "diverged", None):
            self.gh.add("GET", f"/compare/master...{OLD}", {"status": status})
            with self.assertRaisesRegex(publish.Error, "is no commit of master"):
                publish.release(self.gh.github(), "12", OLD, [])
        self.assertNotIn("POST", [c[0] for c in self.gh.calls])

    def test_release_needs_a_free_tag(self):
        self.gh.add("GET", "/git/ref/tags/2026-11c", {"ref": "refs/tags/2026-11c"})
        with self.assertRaises(publish.Error):
            publish.release(self.gh.github(), "12", OLD, [])

    def test_backmerge(self):
        self.gh.add("POST", "/pulls", {"html_url": "https://github.com/mailcow/mailcow-dockerized/pull/13"}, status=201)
        self.assertTrue(publish.backmerge(self.gh.github(), "2026-11c").endswith("/pull/13"))
        post = self.gh.calls[-1]
        self.assertEqual((post[3]["head"], post[3]["base"]), ("master", "staging"))
        self.gh.add("POST", "/pulls", {"errors": [{"message": "A pull request already exists for mailcow:master."}]}, status=422)
        self.assertEqual(publish.backmerge(self.gh.github(), "2026-11c"), "open already or nothing to merge")
        self.gh.add("POST", "/pulls", {"message": "Validation Failed", "errors": [{"message": "other"}]}, status=422)
        with self.assertRaises(publish.Error):
            publish.backmerge(self.gh.github(), "2026-11c")

    def test_handover_instead_of_merge_and_release(self):
        self.gh.add("POST", "/issues/12/comments", {"id": 1}, status=201)
        changed = [{"image": "ghcr.io/mailcow/nginx", "old": "1.30.7-1", "new": "1.30.8-1"}]
        self.assertEqual(publish.handover(self.gh.github(), "12", HEAD, changed), "2026-11c")
        self.assertEqual([c[0] for c in self.gh.calls], ["GET", "GET", "POST"])
        body = self.gh.calls[-1][3]["body"]
        self.assertTrue(body.startswith(publish.HANDOVER_MARK.format(sha=HEAD) + "\n"))
        self.assertIn(f"while its head is still {HEAD[:12]}", body)
        self.assertIn("(now `2026-11c`)", body)
        self.assertTrue(body.endswith("\n    - [Nginx] Update to 1.30.8 (#12)\n\n    Images:\n"
                                      "    - ghcr.io/mailcow/nginx: 1.30.7-1 -> 1.30.8-1\n"))
        gh = FakeGitHub()
        gh.add("GET", "/issues/12/comments", [{"user": {"login": BOT_LOGIN, "type": "Bot"}, "body": body,
                                               "created_at": "2026-12-14T12:00:00Z",
                                               "updated_at": "2026-12-14T12:00:00Z"}])
        self.assertTrue(publish.Check(gh.github()).handed_over(12, HEAD))

    def test_handover_failure(self):
        self.gh.add("POST", "/issues/12/comments", {"message": "Validation Failed"}, status=422)
        with self.assertRaises(publish.Error):
            publish.handover(self.gh.github(), "12", HEAD, [])

    def test_outputs_without_line_breaks(self):
        with self.assertRaises(publish.Error):
            publish.write_outputs({"release": "2026-11c\nready=true"})


class ChangesTest(unittest.TestCase):
    COMPOSE = ("services:\n  a:\n    image: ghcr.io/mailcow/nginx:1.30.7-1\n  b:\n    image: mariadb:10.11.20\n"
               "  c:\n    image: redis:7.4.12-alpine\n")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.git("init", "-q", "-b", "master")
        self.git("config", "user.email", "ci@example.org")
        self.git("config", "user.name", "ci")
        self.base = self.commit(self.COMPOSE)

    def git(self, *args):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        return subprocess.run(["git", "-C", self.tmp.name, *args], check=True, capture_output=True, text=True,
                              env=env).stdout

    def commit(self, compose):
        with open(os.path.join(self.tmp.name, "docker-compose.yml"), "w") as f:
            f.write(compose)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", "change")
        return self.git("rev-parse", "HEAD").strip()

    def test_tags_since_the_branch_point(self):
        self.git("checkout", "-q", "-b", "maint/updates")
        head = self.commit(self.COMPOSE.replace("nginx:1.30.7-1", "nginx:1.30.8-1").replace("10.11.20", "10.11.21")
                           + "  d:\n    image: memcached:1.6.46-alpine\n")
        self.git("checkout", "-q", "master")
        self.commit(self.COMPOSE.replace("redis:7.4.12-alpine", "redis:7.4.13-alpine"))
        self.assertEqual(publish.changes(self.tmp.name, "refs/heads/master", head), [
            {"image": "ghcr.io/mailcow/nginx", "old": "1.30.7-1", "new": "1.30.8-1"},
            {"image": "mariadb", "old": "10.11.20", "new": "10.11.21"},
            {"image": "memcached", "old": None, "new": "1.6.46-alpine"}])
        self.assertEqual(publish.changes(self.tmp.name, "refs/heads/master", "refs/heads/master"), [])
        for base in ("--output=x", "master"):
            with self.assertRaises(publish.images.Error):
                publish.changes(self.tmp.name, base, head)

    def test_read_changes(self):
        path = os.path.join(self.tmp.name, "changes.json")
        for data, good in (([{"image": "mariadb", "old": "10.11.20", "new": None}], True),
                           ([{"image": "mariadb", "old": "10.11.20", "new": "x y"}], False),
                           ([{"image": "Mariadb\n", "old": None, "new": "1"}], False), ({"image": "x"}, False)):
            with open(path, "w") as f:
                json.dump(data, f)
            if good:
                self.assertEqual(publish.read_changes(path), data)
            else:
                with self.assertRaises((publish.Error, publish.images.Error)):
                    publish.read_changes(path)


class GitHubTest(unittest.TestCase):
    def test_login_of_the_bot(self):
        self.assertEqual(publish.GitHub(REPO, "token", bot=BOT_LOGIN).bot, BOT_LOGIN)
        self.assertIsNone(publish.GitHub(REPO, "token").bot)
        for bad in ("", "mailcow-maintenance", "lynn", f"{BOT_LOGIN} ", "-x[bot]"):
            with self.assertRaises(publish.images.Error):
                publish.GitHub(REPO, "token", bot=bad)

    def test_token_stays_off_redirects(self):
        requests = []

        def opener(request, timeout):
            requests.append(request)
            return Response(200, {})

        publish.GitHub(REPO, "token", opener=opener).request("GET", "/pulls/1")
        self.assertEqual(requests[0].get_header("Authorization"), "Bearer token")
        moved = urllib.request.HTTPRedirectHandler().redirect_request(
            requests[0], None, 301, "Moved Permanently", {}, "https://elsewhere.example/x")
        self.assertIsNone(moved.get_header("Authorization"))


class MainTest(unittest.TestCase):
    def test_images_only_with_the_sealed_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            expected, artifact = os.path.join(tmp, "expected.json"), os.path.join(tmp, "images.json")
            with open(expected, "w") as f:
                json.dump(ImagesTest.EXPECTED[:1], f)
            with open(artifact, "w") as f:
                json.dump([{"name": "nginx", "tag": "1.30.8-1", "digest": DIGEST}], f)
            with open(artifact, "rb") as f:
                sealed = "sha256:" + hashlib.sha256(f.read()).hexdigest()
            for digest, code in ((sealed, 0), (LIST, 1), (sealed[7:], 1)):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    self.assertEqual(publish.main(["images", "--expected", expected, "--artifact", artifact,
                                                   "--digest", digest]), code, digest)
                if code == 0:
                    self.assertEqual(json.loads(out.getvalue()), [{"name": "nginx", "tag": "1.30.8-1", "digest": DIGEST}])
                else:
                    self.assertIn("error:", err.getvalue())

    def test_check_needs_the_login_of_the_bot(self):
        env = {"GITHUB_REPOSITORY": REPO, "MAINT_BOT_LOGIN": ""}
        err = io.StringIO()
        with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.object(publish, "Check") as check, \
                contextlib.redirect_stderr(err):
            self.assertEqual(publish.main(["check"]), 1)
        check.assert_not_called()
        self.assertIn("MAINT_BOT_LOGIN", err.getvalue())

    def test_recheck_follows_the_mode(self):
        for value, expected in (("false", False), ("true", True)):
            env = {"GITHUB_REPOSITORY": REPO, "AUTO_MERGE": value}
            with unittest.mock.patch.dict(os.environ, env), unittest.mock.patch.object(publish, "recheck") as recheck, \
                    contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(publish.main(["recheck", "--pr", "12", "--head-sha", HEAD, "--digest", LIST]), 0)
            self.assertEqual(recheck.call_args.kwargs, {"auto_merge": expected})

    def test_automatic_merging_only_with_true(self):
        for value, expected in ((None, False), ("", False), ("false", False), ("True", False), ("1", False),
                                ("true", True)):
            env = {"GITHUB_REPOSITORY": REPO, "PATH": os.environ.get("PATH", "")}
            if value is not None:
                env["AUTO_MERGE"] = value
            with unittest.mock.patch.dict(os.environ, env, clear=True), \
                    unittest.mock.patch.object(publish, "Check") as check, \
                    contextlib.redirect_stdout(io.StringIO()):
                check.return_value.run.return_value = {"ready": "false"}
                check.return_value.reason = "nothing to do"
                self.assertEqual(publish.main(["check"]), 0)
            self.assertEqual(check.call_args.kwargs, {"auto_merge": expected}, value)


if __name__ == "__main__":
    unittest.main()
