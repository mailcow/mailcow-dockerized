#!/usr/bin/env python3
"""Publish step of the maintenance workflows (.github/workflows/maintenance_publish.yml).

check      finds the oldest maintenance pull request that is ready: approved, CI green, nothing protected changed
images     compares the image list the CI sealed with the images the pull request needs
changes    lists the images in docker-compose.yml whose tag the pull request changes
promote    copies the tested images by digest to their final tags
recheck    before the copy and right before the merge: the pull request is still ready, for the same head and image list
merge      merges the pull request at the checked commit
release    creates the next revision release
backmerge  opens the pull request master -> staging
handover   instead of merge, release and backmerge: tells the maintainers on the pull request what is left to do

Merge, release and backmerge only run with the repository variable MAINT_AUTO_MERGE=true (AUTO_MERGE in check).

Tokens come from GH_TOKEN and REGISTRY_USER/REGISTRY_PASSWORD and are only sent to GitHub.
"""

import argparse
import datetime
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import images  # noqa: E402

API = "https://api.github.com"
BASE_BRANCH = "master"
BRANCH_PREFIXES = ("maint/",)
# The CI of a maintenance branch runs them from the branch, they have to be those of master.
CI_PATHS = (".github", "helper-scripts/ci", "helper-scripts/dev_tests", "tests/ci")
PROTECTED_PATHS = tuple(path + "/" for path in CI_PATHS)
ALLOWED_ROLES = {"admin", "maintain"}
# The update bot moves a pull request with this label to staging, it is never published.
STAGING_LABEL = "staging"
CI_WORKFLOW = "maintenance_ci.yml"
# The job stack of maintenance_ci.yml and staging_images.yml carries the digest of the image list it tested in its
# name, the job images uploads the list as this artifact.
STACK_JOB_RE = re.compile(r"stack (?P<digest>sha256:[0-9a-f]{64})")
IMAGES_ARTIFACT = "images"
MERGE_METHOD = "squash"
BASE_EVENTS = {"base_ref_changed", "automatic_base_change_succeeded", "automatic_base_change_failed"}
HANDOVER_MARK = "<!-- maintenance publish: images of {sha} published -->"

REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
SHA_RE = re.compile(r"[0-9a-f]{40}")
BRANCH_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._/-]{0,200}")
LOGIN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}(\[bot\])?")
BOT_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}\[bot\]")
NUMBER_RE = re.compile(r"[1-9][0-9]{0,19}")
REF_LINE_RE = re.compile(r"\s*image:\s*(?P<repo>[a-z0-9][a-z0-9._/-]*):(?P<tag>[A-Za-z0-9_][A-Za-z0-9._-]{0,127})\s*")
REPO_REF_RE = re.compile(r"[a-z0-9][a-z0-9._/-]*")


class Error(Exception):
    pass


def valid(pattern, value, what):
    return images.valid(pattern, value, what)


def timestamp(value):
    return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def printable(text):
    """Text from outside on one line for the log and the job summary."""
    return "".join(c if c.isprintable() else "?" for c in str(text))


def not_after(first, second):
    """Whether the GitHub time first is not later than second, False if one is missing."""
    try:
        return timestamp(first) <= timestamp(second)
    except (TypeError, ValueError):
        return False


class GitHub:
    def __init__(self, repo, token, opener=urllib.request.urlopen, bot=None):
        """bot is the login of the GitHub App of the maintenance workflows (repository variable MAINT_BOT_LOGIN)."""
        self.repo = valid(REPO_RE, repo, "repository")
        self.token = token
        self.opener = opener
        self.bot = None if bot is None else valid(BOT_RE, bot, "MAINT_BOT_LOGIN")

    def request(self, method, path, body=None):
        """Returns (status, data, link header). Errors from GitHub raise, 404 and 422 are returned."""
        url = path if path.startswith(API + "/") else f"{API}/repos/{self.repo}{path}"
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(url, data=data, method=method, headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "mailcow-maintenance",
        })
        if self.token:
            request.add_unredirected_header("Authorization", f"Bearer {self.token}")
        if data is not None:
            request.add_header("Content-Type", "application/json")
        try:
            with self.opener(request, timeout=60) as response:
                raw = response.read()
                return response.status, json.loads(raw) if raw else None, response.headers.get("Link", "")
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                answer = json.loads(raw) if raw else {}
            except ValueError:
                answer = {}
            if e.code in (404, 422):
                return e.code, answer, ""
            raise Error(f"GitHub answered {e.code} for {method} {path}: {str(answer.get('message', ''))[:200]}")

    def get(self, path):
        status, data, _ = self.request("GET", path)
        if status != 200:
            raise Error(f"GitHub answered {status} for GET {path}")
        return data

    def paginate(self, path, key=None, pages=20):
        separator = "&" if "?" in path else "?"
        url, items = f"{path}{separator}per_page=100", []
        for _ in range(pages):
            status, data, link = self.request("GET", url)
            if status != 200:
                raise Error(f"GitHub answered {status} for GET {url}")
            items.extend(data[key] if key else data)
            match = re.search(r'<(https://api\.github\.com/[^>]+)>;\s*rel="next"', link)
            if not match:
                return items
            url = match.group(1)
        raise Error(f"more than {pages} pages for {path}")


def ci_run(gh, head_sha, branch):
    """The last run of maintenance_ci.yml for a push of head_sha to branch of this repository, or None.

    Runs of other events can come from other workflow files, e.g. of a pull request against another branch.
    """
    query = urllib.parse.urlencode({"event": "push", "branch": branch, "head_sha": head_sha})
    runs = [run for run in gh.get(f"/actions/workflows/{CI_WORKFLOW}/runs?{query}").get("workflow_runs") or []
            if run.get("event") == "push" and run.get("head_sha") == head_sha and run.get("head_branch") == branch
            and (run.get("head_repository") or {}).get("full_name") == gh.repo
            and str(run.get("path")).split("@")[0] == f".github/workflows/{CI_WORKFLOW}"]
    return max(runs, key=lambda r: (timestamp(r["created_at"]), r["id"])) if runs else None


def sealed_list(gh, run_id):
    """(digest, None) of the image list a run of maintenance_ci.yml or staging_images.yml tested, or (None, reason).

    The job stack carries the digest in its name, later uploads cannot change it. Only a list of the first
    attempt counts: code of the run reaches the runner only after the job images, a re-run comes after it.
    The artifact has to be the one the job images uploaded.
    """
    run_id = int(run_id)
    jobs = gh.paginate(f"/actions/runs/{run_id}/jobs?filter=latest", key="jobs")
    lists = [job for job in jobs if job.get("name") == "images"]
    seals = [STACK_JOB_RE.fullmatch(str(job.get("name"))) for job in jobs if job.get("conclusion") == "success"]
    seals = [match.group("digest") for match in seals if match]
    if len(lists) != 1 or lists[0].get("conclusion") != "success" or len(seals) != 1:
        return None, "the run has no tested image list"
    if lists[0].get("run_attempt") != 1:
        return None, "the image list comes from a re-run, only the first attempt of a run counts"
    query = urllib.parse.urlencode({"name": IMAGES_ARTIFACT})
    uploads = [item for item in gh.paginate(f"/actions/runs/{run_id}/artifacts?{query}", key="artifacts")
               if item.get("name") == IMAGES_ARTIFACT]
    if len(uploads) != 1 or not not_after(uploads[0].get("created_at"), lists[0].get("completed_at")):
        return None, "the image list was not uploaded by the job images"
    return seals[0], None


class Check:
    """Decides which maintenance pull request may be published. Every reason to stop ends up in self.reason.

    Without auto_merge a pull request whose images were handed over for its head commit waits for a person.
    """

    def __init__(self, gh, auto_merge=False):
        self.gh = gh
        self.auto_merge = auto_merge
        self.roles = {}
        self.trees = {}
        self.master = None
        self.reason = ""

    def role(self, login):
        if not isinstance(login, str) or not LOGIN_RE.fullmatch(login):
            return None
        if login not in self.roles:
            status, data, _ = self.gh.request("GET", f"/collaborators/{login}/permission")
            self.roles[login] = data.get("role_name") if status == 200 else None
        return self.roles[login]

    def maintainer(self, login):
        return self.role(login) in ALLOWED_ROLES

    def run(self):
        """Looks at every open maintenance pull request, oldest first, and returns the first one that is ready.

        GitHub keeps only the newest waiting run of the workflow, so no run may rely on its own trigger.
        """
        query = urllib.parse.urlencode({"state": "open", "base": BASE_BRANCH})
        pulls = {}
        for pull in self.gh.paginate(f"/pulls?{query}"):
            head = pull.get("head") or {}
            ours = (head.get("repo") or {}).get("full_name") == self.gh.repo
            if ours and str(head.get("ref", "")).startswith(BRANCH_PREFIXES):
                pulls[int(valid(NUMBER_RE, str(pull.get("number")), "pull request number"))] = pull
        reasons = []
        for number in sorted(pulls):
            try:
                outputs = self.check_pull(number, pulls[number])
            except (Error, images.Error, AttributeError, KeyError, TypeError, ValueError) as e:
                outputs = self.stop(f"cannot be checked: {printable(e)}")
            self.reason = f"#{number}: {self.reason}"
            if outputs["ready"] == "true":
                return outputs
            reasons.append(self.reason)
        return self.stop("; ".join(reasons) or f"no open maintenance pull request against {BASE_BRANCH}")

    def check_pull(self, number, pull):
        head_sha = valid(SHA_RE, pull["head"].get("sha"), "head commit")
        valid(BRANCH_RE, pull["head"].get("ref"), "head branch")
        if pull.get("draft"):
            return self.stop("is a draft")
        if any(label.get("name") == STAGING_LABEL for label in pull.get("labels") or []):
            return self.stop(f"has the label {STAGING_LABEL}, it goes to staging")
        if pull["base"]["ref"] != BASE_BRANCH:
            return self.stop(f"is no pull request against {BASE_BRANCH}")
        current = self.gh.get(f"/pulls/{number}")
        if current.get("state") != "open":
            return self.stop("is closed")
        if (current.get("head") or {}).get("sha") != head_sha:
            return self.stop("got a new push during the check")
        if current.get("mergeable") is False:
            return self.stop(f"has conflicts with {BASE_BRANCH}")
        events = list(self.gh.paginate(f"/issues/{number}/timeline"))
        if any(event.get("event") in BASE_EVENTS for event in events):
            return self.stop("had another base branch, approvals only count in a new pull request")
        reopened = [timestamp(event.get("created_at")) for event in events if event.get("event") == "reopened"]

        for item in self.gh.paginate(f"/pulls/{number}/files"):
            for path in (item.get("filename"), item.get("previous_filename")):
                if path and path.startswith(PROTECTED_PATHS):
                    return self.stop(f"changes {printable(path)}, such changes go through staging")
        master = self.master_trees()
        differ = [path for path, tree in self.ci_trees(head_sha).items() if tree != master[path]]
        if differ:
            return self.stop(f"{', '.join(differ)} not as on {BASE_BRANCH}, update the branch")

        latest = ci_run(self.gh, head_sha, pull["head"]["ref"])
        if latest is None:
            return self.stop(f"no CI run for {head_sha[:12]}")
        if latest.get("status") != "completed":
            return self.stop("CI is still running")
        if latest.get("conclusion") != "success":
            return self.stop(f"the last CI run ended with {latest.get('conclusion')}")
        digest, problem = sealed_list(self.gh, latest["id"])
        if problem:
            return self.stop(problem)

        latest_review = {}
        for review in self.gh.paginate(f"/pulls/{number}/reviews"):
            login = (review.get("user") or {}).get("login")
            if login and review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                latest_review[login] = review
        blocked = sorted(u for u, r in latest_review.items() if r["state"] == "CHANGES_REQUESTED" and self.maintainer(u))
        if blocked:
            return self.stop(f"changes requested by {', '.join(blocked)}")
        approved = sorted(u for u, r in latest_review.items()
                          if r["state"] == "APPROVED" and r.get("commit_id") == head_sha and self.maintainer(u)
                          and all(timestamp(r.get("submitted_at")) > time for time in reopened))
        if not approved:
            return self.stop(f"no approval of a maintainer for {head_sha[:12]}")
        if not self.auto_merge and self.handed_over(number, head_sha):
            return self.stop(f"images of {head_sha[:12]} are published, a maintainer merges it")
        self.reason = f"approved by {', '.join(approved)}"
        return {"ready": "true", "pr": str(number), "head": head_sha, "run_id": str(latest["id"]),
                "images_digest": digest}

    def ci_trees(self, commit):
        """{path: git tree} of CI_PATHS at a commit, None for a missing folder."""
        tree = valid(SHA_RE, (self.gh.get(f"/git/commits/{commit}").get("tree") or {}).get("sha"), "tree")
        return {path: self.subtree(tree, path.split("/")) for path in CI_PATHS}

    def subtree(self, tree, names):
        for name in names:
            if tree not in self.trees:
                entries = self.gh.get(f"/git/trees/{tree}").get("tree") or []
                self.trees[tree] = {e.get("path"): valid(SHA_RE, e.get("sha"), "tree")
                                    for e in entries if e.get("type") == "tree"}
            tree = self.trees[tree].get(name)
            if tree is None:
                return None
        return tree

    def master_trees(self):
        if self.master is None:
            ref = self.gh.get(f"/git/ref/heads/{BASE_BRANCH}")
            self.master = self.ci_trees(valid(SHA_RE, (ref.get("object") or {}).get("sha"), f"head of {BASE_BRANCH}"))
        return self.master

    def handed_over(self, number, head_sha):
        mark = HANDOVER_MARK.format(sha=head_sha)
        return self.gh.bot is not None and any(
            (comment.get("user") or {}).get("login") == self.gh.bot and str(comment.get("body")).startswith(mark + "\n")
            and comment.get("created_at") is not None and comment.get("updated_at") == comment.get("created_at")
            for comment in self.gh.paginate(f"/issues/{number}/comments"))

    def stop(self, reason):
        self.reason = reason
        return {"ready": "false"}


def check_images(expected, artifact):
    """The CI artifact has to list exactly the images of the pull request, each with a digest."""
    wanted = {(b["name"], b["tag"]) for b in expected}
    if not isinstance(artifact, list):
        raise Error("the image list of the CI run is no list")
    result = []
    for item in artifact:
        if not isinstance(item, dict):
            raise Error("unexpected entry in the image list of the CI run")
        name = valid(images.NAME_RE, item.get("name"), "image name")
        tag = valid(images.TAG_RE, item.get("tag"), f"tag of {name}")
        digest = valid(images.DIGEST_RE, item.get("digest"), f"digest of {name}")
        result.append({"name": name, "tag": tag, "digest": digest})
    found = {(i["name"], i["tag"]) for i in result}
    if found != wanted or len(found) != len(result):
        raise Error(f"the CI built {sorted(found)}, the pull request needs {sorted(wanted)}")
    return sorted(result, key=lambda i: i["name"])


def compose_refs(text):
    """Returns {repository: tag} of the images with a tag in a compose file, mailcow and others."""
    refs = {}
    for line in text.splitlines():
        match = REF_LINE_RE.fullmatch(line)
        if match:
            refs[match.group("repo")] = match.group("tag")
    return refs


def changes(repo, base, head):
    """Images whose tag changed since head branched off base."""
    valid(images.REF_RE, base, "base ref")
    valid(images.REF_RE, head, "head ref")
    fork = valid(images.REF_RE, images.git(repo, "merge-base", base, head).strip(), "merge base")
    old = compose_refs(images.git_show(repo, fork, images.COMPOSE))
    new = compose_refs(images.git_show(repo, head, images.COMPOSE))
    return [{"image": name, "old": old.get(name), "new": new.get(name)}
            for name in sorted(set(old) | set(new)) if old.get(name) != new.get(name)]


def read_changes(path):
    with open(path, encoding="utf-8") as f:
        items = json.load(f)
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise Error(f"{path} is no list of changes")
    for item in items:
        valid(REPO_REF_RE, item.get("image"), "image")
        for key in ("old", "new"):
            if item.get(key) is not None:
                valid(images.TAG_RE, item[key], f"tag of {item['image']}")
    return items


def promote(items, owner, user=None, password=None, run=images.run, digest_of=images.registry_digest):
    """Copies ghcr.io/<owner>/ci@<digest> to ghcr.io/<owner>/<name>:<tag>, never over another digest."""
    valid(images.NAME_RE, owner, "owner")
    for item in items:
        final = f"ghcr.io/{owner}/{item['name']}:{item['tag']}"
        source = f"ghcr.io/{owner}/ci@{item['digest']}"
        current = digest_of(final, user, password)
        if current is None:
            code, out = run(["docker", "buildx", "imagetools", "create", "--tag", final, source], timeout=900)
            if code != 0:
                raise Error(f"copying {source} to {final} failed: {out.strip()[-500:]}")
            current = digest_of(final, user, password)
        if current != item["digest"]:
            raise Error(f"{final} has digest {current}, the CI tested {item['digest']}")
        print(f"{final} = {current}")


def recheck(gh, number, head_sha, digest, auto_merge=False):
    check = Check(gh, auto_merge=auto_merge)
    outputs = check.check_pull(number, gh.get(f"/pulls/{number}"))
    if outputs["ready"] != "true":
        raise Error(f"#{number} is not ready any more: {check.reason}")
    if (outputs["head"], outputs["images_digest"]) != (head_sha, digest):
        raise Error(f"#{number} changed after the check")


def merge(gh, number, head_sha):
    pull = gh.get(f"/pulls/{number}")
    if (pull.get("base") or {}).get("ref") != BASE_BRANCH:
        raise Error(f"#{number} is no pull request against {BASE_BRANCH} any more")
    status, data, _ = gh.request("PUT", f"/pulls/{number}/merge", {
        "sha": head_sha,
        "merge_method": MERGE_METHOD,
        "commit_title": f"{pull['title']} (#{number})",
    })
    if status != 200 or not data.get("merged"):
        raise Error(f"merging #{number} failed: {str((data or {}).get('message', ''))[:200]}")
    merge_sha = valid(SHA_RE, data.get("sha"), "merge commit")
    branch = pull["head"]["ref"]
    if (pull["head"].get("repo") or {}).get("full_name") == gh.repo and branch.startswith("maint/"):
        gh.request("DELETE", "/git/refs/heads/" + urllib.parse.quote(branch, safe="/"))
    return merge_sha


def release_notes(pull, number, changed):
    lines = ["Maintenance update.", "", f"- {pull['title']} (#{number})"]
    if changed:
        lines += ["", "Images:"] + [f"- {c['image']}: {c['old'] or 'new'} -> {c['new'] or 'removed'}" for c in changed]
    return lines


def release(gh, number, merge_sha, changed):
    valid(SHA_RE, merge_sha, "merge commit")
    if gh.get(f"/compare/{BASE_BRANCH}...{merge_sha}").get("status") not in ("identical", "behind"):
        raise Error(f"{merge_sha[:12]} is no commit of {BASE_BRANCH}")
    latest = gh.get("/releases/latest").get("tag_name")
    name = images.next_release(latest)
    status, _, _ = gh.request("GET", f"/git/ref/tags/{name}")
    if status != 404:
        raise Error(f"tag {name} exists already")
    pull = gh.get(f"/pulls/{number}")
    status, data, _ = gh.request("POST", "/releases", {
        "tag_name": name,
        "target_commitish": merge_sha,
        "name": name,
        "body": "\n".join(release_notes(pull, number, changed)) + "\n",
        "make_latest": "true",
    })
    if status != 201:
        raise Error(f"creating release {name} failed: {str((data or {}).get('message', ''))[:200]}")
    return name


def backmerge(gh, release_name):
    status, data, _ = gh.request("POST", "/pulls", {
        "title": f"Merge master into staging after {release_name}",
        "head": "master",
        "base": "staging",
        "body": f"Brings the maintenance release {release_name} back into staging. Merge with a merge commit.",
    })
    if status == 201:
        return data["html_url"]
    errors = " ".join(str(e.get("message", "")) for e in (data or {}).get("errors", []) if isinstance(e, dict))
    if status == 422 and ("already exists" in errors or "No commits between" in errors):
        return "open already or nothing to merge"
    raise Error(f"opening the back-merge pull request failed: {str((data or {}).get('message', ''))[:200]} {errors[:200]}")


def handover(gh, number, head_sha, changed):
    """Instead of merge, release and backmerge: the comment marks the head commit as published, see Check."""
    valid(SHA_RE, head_sha, "head commit")
    pull = gh.get(f"/pulls/{number}")
    name = images.next_release(gh.get("/releases/latest").get("tag_name"))
    lines = [
        HANDOVER_MARK.format(sha=head_sha),
        f"The tested images of {head_sha[:12]} are published. While the repository variable `MAINT_AUTO_MERGE` "
        "is not `true`, a maintainer finishes the update:",
        "",
        f"1. Merge this pull request (squash) while its head is still {head_sha[:12]}, then delete its branch. "
        "After a new push wait for a new comment.",
        f"2. Create the next release (now `{name}`) on the merge commit with the text below.",
        "3. Open the pull request `master` -> `staging` and merge it with a merge commit.",
        "",
        "Release text:",
        "",
        *("    " + line if line else "" for line in release_notes(pull, number, changed)),
    ]
    status, data, _ = gh.request("POST", f"/issues/{number}/comments", {"body": "\n".join(lines) + "\n"})
    if status != 201:
        raise Error(f"commenting on #{number} failed: {str((data or {}).get('message', ''))[:200]}")
    return name


def write_outputs(values):
    path = os.environ.get("GITHUB_OUTPUT")
    lines = [f"{key}={value}" for key, value in values.items()]
    for line in lines:
        if "\n" in line or "\r" in line:
            raise Error("output with a line break")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("".join(line + "\n" for line in lines))
    else:
        print("\n".join(lines))


def summary(text):
    print(text)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text + "\n")


def owner_from_env():
    return valid(REPO_RE, os.environ.get("GITHUB_REPOSITORY", ""), "GITHUB_REPOSITORY").split("/")[0].lower()


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check")
    p = sub.add_parser("images")
    p.add_argument("--expected", required=True, help="output of images.py detect")
    p.add_argument("--artifact", required=True, help="images.json of the CI run")
    p.add_argument("--digest", required=True, help="images_digest of check")
    p = sub.add_parser("changes")
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p = sub.add_parser("promote")
    p.add_argument("--images", required=True, help="output of the images command")
    p = sub.add_parser("recheck")
    p.add_argument("--pr", required=True)
    p.add_argument("--head-sha", required=True)
    p.add_argument("--digest", required=True, help="images_digest of check")
    p = sub.add_parser("merge")
    p.add_argument("--pr", required=True)
    p.add_argument("--head-sha", required=True)
    p = sub.add_parser("release")
    p.add_argument("--pr", required=True)
    p.add_argument("--merge-sha", required=True)
    p.add_argument("--changes", required=True, help="output of the changes command")
    p = sub.add_parser("backmerge")
    p.add_argument("--release", required=True)
    p = sub.add_parser("handover")
    p.add_argument("--pr", required=True)
    p.add_argument("--head-sha", required=True)
    p.add_argument("--changes", required=True, help="output of the changes command")
    args = parser.parse_args(argv)

    try:
        if args.command == "images":
            print(json.dumps(check_images(read_json(args.expected), images.read_sealed(args.artifact, args.digest))))
            return 0
        if args.command == "changes":
            print(json.dumps(changes(os.getcwd(), args.base, args.head)))
            return 0
        if args.command == "promote":
            promote(read_json(args.images), owner_from_env(),
                    os.environ.get("REGISTRY_USER"), os.environ.get("REGISTRY_PASSWORD"))
            return 0
        gh = GitHub(os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GH_TOKEN"),
                    bot=os.environ.get("MAINT_BOT_LOGIN"))
        if args.command == "check":
            check = Check(gh, auto_merge=os.environ.get("AUTO_MERGE") == "true")
            outputs = check.run()
            summary(f"{'Ready to publish' if outputs['ready'] == 'true' else 'Not published'}: {check.reason}")
            write_outputs(outputs)
        elif args.command == "recheck":
            number = valid(NUMBER_RE, args.pr, "pull request number")
            recheck(gh, number, valid(SHA_RE, args.head_sha, "head commit"), args.digest,
                    auto_merge=os.environ.get("AUTO_MERGE") == "true")
            summary(f"#{number} is still ready")
        elif args.command == "merge":
            number = valid(NUMBER_RE, args.pr, "pull request number")
            merge_sha = merge(gh, number, valid(SHA_RE, args.head_sha, "head commit"))
            summary(f"Merged #{number} as {merge_sha}")
            write_outputs({"merge_sha": merge_sha})
        elif args.command == "release":
            number = valid(NUMBER_RE, args.pr, "pull request number")
            name = release(gh, number, args.merge_sha, read_changes(args.changes))
            summary(f"Released {name}")
            write_outputs({"release": name})
        elif args.command == "backmerge":
            name = valid(images.RELEASE_RE, args.release, "release")
            summary(f"Back-merge into staging: {backmerge(gh, name)}")
        elif args.command == "handover":
            number = valid(NUMBER_RE, args.pr, "pull request number")
            name = handover(gh, number, args.head_sha, read_changes(args.changes))
            summary(f"Images published, a maintainer merges #{number} and creates the release {name}")
    except (Error, images.Error, OSError, ValueError, KeyError, TypeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
