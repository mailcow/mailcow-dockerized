#!/usr/bin/env python3
"""Images of staging (.github/workflows/staging_check.yml, staging_images.yml and staging_publish.yml).

A tag that master uses is released and never changes. Every other tag in docker-compose.yml of staging is open
until a release: it has to be newer than the tag of master, and staging builds it again when its sources change.

check    tag rules for the images a pull request against staging changes, and the images to test build
plan     open tags of staging that need a build: missing in ghcr.io, built from other sources, or all (--refresh)
publish  copies the images a run of staging_images.yml on the head of staging built and tested to their tags,
         after checking each one against the current staging and master

A tag that exists but was not built by staging (no source annotation) is never touched, the image needs another tag.
Git refs have to be full names or commits, see images.REF_RE.

External programs get argument lists, never a shell. Values from outside are checked against strict patterns.
Registry credentials come from REGISTRY_USER and REGISTRY_PASSWORD, the owner from GITHUB_REPOSITORY, the token for
the GitHub API from GH_TOKEN.
"""

import argparse
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build  # noqa: E402
import images  # noqa: E402
import publish  # noqa: E402


WORKFLOW = ".github/workflows/staging_images.yml"
SHA_RE = re.compile(r"[0-9a-f]{40}")


class Error(Exception):
    pass


def survey(repo, master, ref):
    """The mailcow images of ref, measured against master: {name: {"tag", "master", "source", "error"}}.

    A tag that master uses is released, the folder of the image has to be the one of master then.
    Any other tag is open and has to be newer than the tag of master, the tag of a new image a version tag.
    """
    released = images.compose_images(images.git_show(repo, master, images.COMPOSE))
    tags = images.compose_images(images.git_show(repo, ref, images.COMPOSE))
    trees, master_trees = images.dockerfile_trees(repo, ref), images.dockerfile_trees(repo, master)
    found = {}
    for name, tag in sorted(tags.items()):
        old = released.get(name)
        entry = {"tag": tag, "master": old, "source": None, "error": None}
        found[name] = entry
        if name not in trees:
            entry["error"] = f"{images.REGISTRY}/{name} has no folder {images.DOCKERFILES}/{name}"
            continue
        entry["source"] = images.image_source(repo, ref, name, tags, trees)
        if tag == old:
            if name not in master_trees or \
                    entry["source"] != images.image_source(repo, master, name, released, master_trees):
                entry["error"] = (f"{images.DOCKERFILES}/{name} differs from master, which released "
                                  f"{images.REGISTRY}/{name}:{tag}, staging needs a newer tag")
        elif old is not None and not images.newer_tag(tag, old):
            entry["error"] = f"{images.REGISTRY}/{name}:{tag} has to be newer than {old}, the tag of master"
        elif old is None and images.tag_key(tag) is None:
            entry["error"] = f"{images.REGISTRY}/{name}:{tag} is no version tag such as 1.0 or 1.2.3-1"
    return found


def check(repo, master, base, head, owner, lookup=images.registry_annotations):
    """Images a pull request changes, their tag or sources differ from base. Returns (images to build, errors).

    A tag that exists and was not built by staging is reported already here. The lookup is anonymous (pull requests
    from forks), a lookup that fails is left to plan after the merge.
    """
    before = survey(repo, master, base)
    builds, errors = [], []
    for name, entry in survey(repo, master, head).items():
        old = before.get(name) or {}
        if (old.get("tag"), old.get("source")) == (entry["tag"], entry["source"]):
            continue
        if entry["error"]:
            errors.append(entry["error"])
        elif entry["tag"] != entry["master"]:
            final = final_image(owner, name, entry["tag"])
            try:
                found = lookup(final, None, None)
            except images.Error:
                found = None
            if foreign(found):
                errors.append(f"{final} exists and was not built by staging, {name} needs another tag")
            else:
                builds.append({"name": name, "tag": entry["tag"]})
    return builds, errors


def final_image(owner, name, tag):
    return f"ghcr.io/{images.valid(images.NAME_RE, owner, 'owner')}/{name}:{tag}"


def foreign(found):
    """The tag exists and staging did not build it: a maintenance update, an old build by hand."""
    return found is not None and images.SOURCE_ANNOTATION not in found["annotations"]


def plan(repo, master, head, owner, refresh=False, user=None, password=None, lookup=images.registry_annotations):
    """Open tags of head to build: missing, built from other sources, or all with refresh."""
    builds, errors = [], []
    for name, entry in survey(repo, master, head).items():
        if entry["error"]:
            errors.append(entry["error"])
            continue
        if entry["tag"] == entry["master"]:
            continue
        final = final_image(owner, name, entry["tag"])
        found = lookup(final, user, password)
        if foreign(found):
            errors.append(f"{final} exists and was not built by staging, {name} needs another tag")
            continue
        if refresh or found is None or found["annotations"].get(images.SOURCE_ANNOTATION) != entry["source"]:
            builds.append({"name": name, "tag": entry["tag"], "source": entry["source"]})
    return builds, errors


def check_run(repo, staging, sha, path):
    """The run has to come from staging_images.yml on the head of staging. Older commits of staging may carry another
    workflow, e.g. one of a merged pull request. Returns why a run of an older commit publishes nothing, None for the head.
    """
    images.valid(SHA_RE, sha, "commit of the run")
    images.valid(images.REF_RE, staging, "staging ref")
    if str(path).split("@")[0] != WORKFLOW:
        raise Error(f"the run comes from {path!r}, not from {WORKFLOW}")
    head = images.git(repo, "rev-parse", "--verify", f"{staging}^{{commit}}").strip()
    if sha == head:
        return None
    code, out = images.run(["git", "-C", repo, "merge-base", "--is-ancestor", sha, staging])
    if code == 0:
        return f"staging moved on to {head[:12]}, the run of that commit publishes"
    if code == 1:
        raise Error(f"{sha} is no commit of staging")
    raise Error(f"git merge-base failed: {out.strip()[-300:]}")


def read_items(path, digest):
    """images.json of a run of staging_images.yml with the sha256 its job stack carries:
    [{"name", "tag", "digest", "source"}]."""
    items = build.image_list(images.read_sealed(path, digest), path)
    for item in items:
        images.valid(images.SOURCE_RE, item.get("source"), f"source of {item['name']}")
    if len({item["name"] for item in items}) != len(items):
        raise Error(f"{path} lists an image twice")
    return items


def publish_items(repo, master, staging, items, owner, user=None, password=None, run=images.run,
                  lookup=images.registry_annotations, digest_of=images.registry_digest):
    """Copies the images of a staging run by digest to their open tags. Returns the copied images.

    An image is left out when staging moved on: other tag, other sources, or master uses the tag now.
    """
    current = survey(repo, master, staging)
    copied = []
    for item in items:
        final = final_image(owner, item["name"], item["tag"])
        entry = current.get(item["name"])
        found = None
        if entry is None or entry["tag"] != item["tag"]:
            why = "staging does not use this tag any more"
        elif entry["error"]:
            why = entry["error"]
        elif entry["tag"] == entry["master"]:
            why = "master uses this tag, it is released"
        elif entry["source"] != item["source"]:
            why = "staging has other sources now, a later run builds them"
        else:
            found = lookup(final, user, password)
            why = "the tag exists and was not built by staging" if foreign(found) else None
        if why:
            print(f"{final} left out: {why}")
            continue
        if found is None or found["digest"] != item["digest"]:
            source = f"ghcr.io/{owner}/ci@{item['digest']}"
            code, out = run(["docker", "buildx", "imagetools", "create", "--tag", final, source], timeout=900)
            if code != 0:
                raise Error(f"copying {source} to {final} failed: {out.strip()[-500:]}")
            digest = digest_of(final, user, password)
            if digest != item["digest"]:
                raise Error(f"{final} has digest {digest}, the run tested {item['digest']}")
        print(f"{final} = {item['digest']}")
        copied.append(final)
    return copied


def report(builds, errors, what):
    for error in errors:
        print(f"error: {error}", file=sys.stderr)
    rows = "".join(f"| {b['name']} | {b['tag']} |\n" for b in builds)
    build.write_github("GITHUB_STEP_SUMMARY", "".join(f"Error: {e}\n\n" for e in errors) +
                       (f"| Image | {what} |\n|---|---|\n" + rows if builds else "No image to build.\n"))
    build.write_github("GITHUB_OUTPUT", f"images={json.dumps(builds)}\ncount={len(builds)}\n")
    print(json.dumps(builds))
    return 1 if errors else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check")
    p.add_argument("--master", required=True)
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--master", required=True)
    p.add_argument("--head", required=True)
    p.add_argument("--refresh", action="store_true", help="build every open tag again")
    p = sub.add_parser("publish")
    p.add_argument("--master", required=True)
    p.add_argument("--staging", required=True)
    p.add_argument("--run-id", required=True, help="id of the run of staging_images.yml")
    p.add_argument("--run-sha", required=True, help="head_sha of the run of staging_images.yml")
    p.add_argument("--run-path", required=True, help="path of its workflow")
    p.add_argument("--images", required=True, help="images.json of the run of staging_images.yml")
    args = parser.parse_args(argv)
    root = os.getcwd()
    user, password = os.environ.get("REGISTRY_USER"), os.environ.get("REGISTRY_PASSWORD")

    try:
        owner = build.owner_from_env()
        if args.command == "check":
            return report(*check(root, args.master, args.base, args.head, owner, images.registry_annotations),
                          "Test build")
        if args.command == "plan":
            return report(*plan(root, args.master, args.head, owner, args.refresh, user, password), "Open tag")
        moved = check_run(root, args.staging, args.run_sha, args.run_path)
        if moved:
            publish.summary(f"Nothing published: {moved}")
            return 0
        gh = publish.GitHub(os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GH_TOKEN"))
        digest, problem = publish.sealed_list(gh, images.valid(publish.NUMBER_RE, args.run_id, "run id"))
        if problem:
            raise Error(problem)
        copied = publish_items(root, args.master, args.staging, read_items(args.images, digest), owner, user, password)
        publish.summary("Published: " + (", ".join(copied) or "nothing"))
    except (Error, build.Error, images.Error, publish.Error, OSError, ValueError, KeyError, TypeError,
            subprocess.TimeoutExpired) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
