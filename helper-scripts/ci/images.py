#!/usr/bin/env python3
"""Image helpers for the maintenance workflows.

Reads the mailcow images from docker-compose.yml, checks and computes their tags,
reads the version of the main component of an image and names the next release.
External programs get argument lists, never a shell. Values from outside are checked
against strict patterns before they are used.
"""

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

COMPOSE = "docker-compose.yml"
DOCKERFILES = "data/Dockerfiles"
REGISTRY = "ghcr.io/mailcow"
# Built by their own workflows, not part of docker-compose.yml.
IGNORED_DIRS = {"backup"}
# Annotation of the manifest list: fingerprint of the sources an image was built from, see image_source.
SOURCE_ANNOTATION = "org.mailcow.source"
MAX_MANIFEST = 1024 * 1024

NAME_RE = re.compile(r"[a-z0-9][a-z0-9._-]*")
TAG_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]{0,127}")
VERSION_RE = re.compile(r"[0-9]{1,9}(?:\.[0-9]{1,9}){1,5}")
# HEAD, a commit or a full ref name: git takes a tag origin/master before the remote branch of that name.
REF_RE = re.compile(r"HEAD|[0-9a-f]{40}|refs/(?:heads|remotes)/(?!.*\.\.)[A-Za-z0-9_][A-Za-z0-9._/-]*")
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
SOURCE_RE = re.compile(r"[0-9a-f]{64}")
OBJECT_RE = re.compile(r"[0-9a-f]{40}(?:[0-9a-f]{24})?")
IMAGE_RE = re.compile(
    r"(?P<repo>ghcr\.io/(?P<path>[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*))"
    r"(?::(?P<tag>[A-Za-z0-9_][A-Za-z0-9._-]{0,127}))?(?:@(?P<digest>sha256:[0-9a-f]{64}))?"
)
IMAGE_LINE_RE = re.compile(r"(?P<indent>\s*)image:\s*(?P<ref>\S+)\s*")
COMPONENT_TAG_RE = re.compile(r"(?P<version>\d+(?:\.\d+)+)-(?P<revision>\d+)")
OWN_TAG_RE = re.compile(r"(?P<major>\d+)\.(?P<minor>\d+)")
RELEASE_RE = re.compile(r"(?P<month>\d{4}-\d{2})(?P<letter>[a-z]?)")

# How to read the version of the main component of an image. Its tag is "<version>-<revision>".
# Images without an entry count their own version (major.minor).
COMPONENT_VERSIONS = {
    "clamd": {"run": ["clamd", "--version"], "match": r"^ClamAV (\d+(?:\.\d+)+)"},
    "dovecot": {"run": ["dovecot", "--version"], "match": r"^(\d+(?:\.\d+)+) "},
    "nginx": {"run": ["nginx", "-v"], "match": r"nginx/(\d+(?:\.\d+)+)"},
    "phpfpm": {"run": ["php", "-r", "echo PHP_VERSION;"], "match": r"^(\d+(?:\.\d+)+)"},
    "postfix": {"run": ["postconf", "-d", "-h", "mail_version"], "match": r"^(\d+(?:\.\d+)+)"},
    "postfix-tlspol": {"run": ["postfix-tlspol", "-version"], "match": r" v(\d+(?:\.\d+)+)"},
    "rspamd": {"run": ["rspamd", "--version"], "match": r" version (\d+(?:\.\d+)+)"},
    # sogod has no version switch, the build checks out this tag.
    "sogo": {"dockerfile": r"^ARG SOGO_VERSION=SOGo-(\d+(?:\.\d+)+)\s*$"},
    "unbound": {"run": ["unbound", "-V"], "match": r"^Version (\d+(?:\.\d+)+)"},
}

MANIFEST_TYPES = ", ".join([
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
])


class Error(Exception):
    pass


def valid(pattern, value, what):
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise Error(f"invalid {what}: {value!r}")
    return value


def compose_images(text):
    """Returns {name: tag} of all ghcr.io/mailcow images in a compose file."""
    images = {}
    for line in text.splitlines():
        match = IMAGE_LINE_RE.fullmatch(line)
        if not match or not match.group("ref").startswith(REGISTRY + "/"):
            if "ghcr.io" in line.lower() and not line.lstrip().startswith("#"):
                raise Error(f"unexpected line with ghcr.io in {COMPOSE}: {line.strip()!r}")
            continue
        name, _, tag = match.group("ref")[len(REGISTRY) + 1:].partition(":")
        valid(NAME_RE, name, "image name")
        valid(TAG_RE, tag, f"tag of {name}")
        if images.get(name, tag) != tag:
            raise Error(f"{REGISTRY}/{name} has more than one tag in {COMPOSE}")
        images[name] = tag
    return images


def set_tag(text, name, tag):
    """Returns the compose file with a new tag for one image."""
    valid(NAME_RE, name, "image name")
    valid(TAG_RE, tag, "tag")
    lines = text.splitlines(keepends=True)
    found = 0
    for i, line in enumerate(lines):
        body = line.rstrip("\r\n")
        match = IMAGE_LINE_RE.fullmatch(body)
        if match and match.group("ref").startswith(f"{REGISTRY}/{name}:"):
            lines[i] = f"{match.group('indent')}image: {REGISTRY}/{name}:{tag}{line[len(body):]}"
            found += 1
    if found != 1:
        raise Error(f"{REGISTRY}/{name} found {found} times in {COMPOSE}, expected once")
    return "".join(lines)


def tag_version(tag):
    match = COMPONENT_TAG_RE.fullmatch(tag)
    return match.group("version") if match else tag


def next_tag(name, tag, version=None):
    """Tag for a new build: new component version -> "<version>-1", same version -> next revision."""
    valid(TAG_RE, tag, f"tag of {name}")
    match = COMPONENT_TAG_RE.fullmatch(tag)
    if name in COMPONENT_VERSIONS:
        if version is None:
            raise Error(f"the next tag of {name} needs the version of the new build")
        valid(VERSION_RE, version, f"version of {name}")
        if match and match.group("version") == version:
            return f"{version}-{int(match.group('revision')) + 1}"
        return f"{version}-1"
    own = OWN_TAG_RE.fullmatch(tag)
    if own:
        width = len(own.group("minor"))
        minor = int(own.group("minor")) + 1
        major = int(own.group("major"))
        if len(str(minor)) > width:
            major, minor = major + 1, 0
        return f"{major}.{minor:0{width}d}"
    if match:
        return f"{match.group('version')}-{int(match.group('revision')) + 1}"
    raise Error(f"cannot count up the tag {tag} of {name}")


def check_tag(name, tag, version):
    """The tag of a component image has to start with the version of its component."""
    if name in COMPONENT_VERSIONS and tag_version(tag) != version:
        raise Error(f"{REGISTRY}/{name}:{tag} contains version {version}, expected tag {version}-<revision>")


def version_key(version):
    return tuple(int(part) for part in version.split(".")) if VERSION_RE.fullmatch(str(version)) else None


def tag_key(tag):
    """Order of the tags of one image: 1.99 < 2.00, 1.14.5 < 1.14.5-1 < 1.14.5-2 < 1.14.6-1. None for other tags."""
    match = COMPONENT_TAG_RE.fullmatch(str(tag))
    version, revision = (match.group("version"), int(match.group("revision"))) if match else (str(tag), 0)
    key = version_key(version)
    return (key, revision) if key else None


def newer_tag(tag, than):
    new, old = tag_key(tag), tag_key(than)
    return new is not None and old is not None and new > old


def next_release(latest):
    """2026-11b -> 2026-11c, 2026-12 -> 2026-12a."""
    match = RELEASE_RE.fullmatch(latest or "")
    if not match:
        raise Error(f"unexpected name of the latest release: {latest!r}")
    letter = match.group("letter")
    if letter == "z":
        raise Error(f"no revision letter left after {latest}")
    return match.group("month") + (chr(ord(letter) + 1) if letter else "a")


def unique_keys(pairs):
    """object_pairs_hook for JSON that Go reads too: Go puts keys that differ only in case into the same field."""
    seen = set()
    for key, _ in pairs:
        if key.casefold() in seen:
            raise ValueError(f"duplicate key {key!r}")
        seen.add(key.casefold())
    return dict(pairs)


def read_sealed(path, digest):
    """JSON file whose sha256 comes from elsewhere, e.g. the image list a CI run sealed in the name of a job."""
    valid(DIGEST_RE, digest, "sha256 of the file")
    with open(path, "rb") as f:
        data = f.read()
    if "sha256:" + hashlib.sha256(data).hexdigest() != digest:
        raise Error(f"{os.path.basename(path)} is not the file with {digest}")
    return json.loads(data)


def run(argv, timeout=120):
    result = subprocess.run(
        argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", timeout=timeout
    )
    return result.returncode, result.stdout


def git(repo, *args):
    """Output of git, its warnings stay out of it."""
    result = subprocess.run(["git", "-C", repo, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            errors="replace", timeout=120)
    if result.returncode != 0:
        raise Error(f"git {args[0]} failed: {(result.stderr or result.stdout).strip()}")
    return result.stdout


def git_show(repo, ref, path):
    valid(REF_RE, ref, "git ref")
    return git(repo, "show", f"{ref}:{path}")


def git_file_exists(repo, ref, path):
    valid(REF_RE, ref, "git ref")
    code, _ = run(["git", "-C", repo, "cat-file", "-e", f"{ref}:{path}"])
    return code == 0


def dockerfile_dirs(paths):
    dirs = set()
    for path in paths:
        parts = path.split("/")
        if len(parts) > 3 and "/".join(parts[:2]) == DOCKERFILES:
            dirs.add(parts[2])
    return dirs


def uses_context(dockerfile, context):
    ctx = re.escape(context)
    return re.search(rf"(?im)(?:--from={ctx}(?![\w.-])|^\s*FROM\s+{ctx}(?![\w.-]))", dockerfile) is not None


def shared_contexts(dockerfile, dirs, names):
    """Folders below data/Dockerfiles that are no image and that a Dockerfile uses as build context (COPY --from=pm)."""
    return [d for d in sorted(dirs) if d not in names and d not in IGNORED_DIRS and NAME_RE.fullmatch(d)
            and uses_context(dockerfile, d)]


def dockerfile_trees(repo, ref):
    """{folder: git tree} of the folders below data/Dockerfiles at a git ref."""
    valid(REF_RE, ref, "git ref")
    trees = {}
    for entry in git(repo, "ls-tree", "-z", f"{ref}:{DOCKERFILES}").split("\0"):
        meta, _, path = entry.partition("\t")
        fields = meta.split(" ")
        if len(fields) == 3 and fields[1] == "tree" and NAME_RE.fullmatch(path):
            trees[path] = valid(OBJECT_RE, fields[2], f"tree of {DOCKERFILES}/{path}")
    return trees


def image_source(repo, ref, name, names, trees=None):
    """Fingerprint of what a build of an image reads at a git ref.

    It covers the git trees of the folder of the image and of the shared contexts it uses.
    """
    valid(NAME_RE, name, "image name")
    trees = dockerfile_trees(repo, ref) if trees is None else trees
    if name not in trees:
        raise Error(f"{DOCKERFILES}/{name} is missing in {ref}")
    dockerfile = git_show(repo, ref, f"{DOCKERFILES}/{name}/Dockerfile")
    parts = [name] + shared_contexts(dockerfile, trees, names)
    return hashlib.sha256("".join(f"{part} {trees[part]}\n" for part in parts).encode()).hexdigest()


def detect(repo, base, head):
    """Images to build for the changes of head since it branched off base, and broken tag rules.

    A change in data/Dockerfiles/<image> (or in a shared build context the Dockerfile uses)
    needs a new tag. A new tag without a change is a rebuild. Later changes on base do not count.
    """
    valid(REF_RE, base, "base ref")
    valid(REF_RE, head, "head ref")
    fork = valid(REF_RE, git(repo, "merge-base", base, head).strip(), "merge base")
    old = compose_images(git_show(repo, fork, COMPOSE))
    new = compose_images(git_show(repo, head, COMPOSE))
    changed = dockerfile_dirs(git(repo, "diff", "--name-only", "--no-renames", "-z", fork, head).split("\0"))
    content = set()
    for directory in sorted(changed - IGNORED_DIRS):
        if directory in new:
            content.add(directory)
            continue
        for name in new:
            path = f"{DOCKERFILES}/{name}/Dockerfile"
            if git_file_exists(repo, head, path) and uses_context(git_show(repo, head, path), directory):
                content.add(name)
    builds, errors = [], []
    for name in sorted(new):
        if old.get(name) != new[name]:
            builds.append({"name": name, "old": old.get(name), "tag": new[name]})
        elif name in content:
            errors.append(f"{DOCKERFILES}/{name} changed, the tag of {REGISTRY}/{name} has to change too")
    return builds, errors


def image_version(name, image, dockerfile=None):
    """Version of the main component, read from the built image (or its Dockerfile)."""
    valid(NAME_RE, name, "image name")
    valid(IMAGE_RE, image, "image")
    source = COMPONENT_VERSIONS.get(name)
    if source is None:
        raise Error(f"{name} carries its own version, there is no component version")
    if "dockerfile" in source:
        if dockerfile is None:
            raise Error(f"the version of {name} is read from its Dockerfile")
        text, pattern = dockerfile, source["dockerfile"]
    else:
        argv = source["run"]
        code, text = run(["docker", "run", "--rm", "--network", "none", "--entrypoint", argv[0], image, *argv[1:]])
        if code != 0:
            raise Error(f"reading the version of {name} failed: {text.strip()[:300]}")
        pattern = source["match"]
    match = re.search(pattern, text, re.M)
    if not match:
        raise Error(f"no version of {name} found in: {text.strip()[:300]}")
    return valid(VERSION_RE, match.group(1), f"version of {name}")


def registry_manifest(image, user=None, password=None, opener=urllib.request.urlopen, method="HEAD"):
    """Digest of ghcr.io/<owner>/<name>:<tag> and, with GET, its manifest. None if the tag does not exist."""
    valid(IMAGE_RE, image, "image")
    match = IMAGE_RE.fullmatch(image)
    if not match.group("tag") or match.group("digest"):
        raise Error(f"expected an image with tag and without digest: {image}")
    path = match.group("path")
    query = urllib.parse.urlencode({"scope": f"repository:{path}:pull", "service": "ghcr.io"})
    request = urllib.request.Request(f"https://ghcr.io/token?{query}")
    if user and password:
        basic = base64.b64encode(f"{user}:{password}".encode()).decode()
        request.add_unredirected_header("Authorization", f"Basic {basic}")
    try:
        with opener(request, timeout=30) as response:
            token = json.load(response).get("token")
    except urllib.error.HTTPError as e:
        raise Error(f"ghcr.io refused a token for {path}: HTTP {e.code}")
    if not isinstance(token, str) or not token:
        raise Error(f"ghcr.io sent no token for {path}")
    request = urllib.request.Request(f"https://ghcr.io/v2/{path}/manifests/{match.group('tag')}", method=method,
                                     headers={"Accept": MANIFEST_TYPES})
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with opener(request, timeout=30) as response:
            digest = response.headers.get("Docker-Content-Digest")
            body = response.read(MAX_MANIFEST + 1) if method == "GET" else None
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise Error(f"ghcr.io answered HTTP {e.code} for {image}")
    digest = valid(DIGEST_RE, digest, f"digest of {image}")
    if body is None:
        return digest, None
    if len(body) > MAX_MANIFEST or "sha256:" + hashlib.sha256(body).hexdigest() != digest:
        raise Error(f"the manifest of {image} does not match its digest")
    try:
        manifest = json.loads(body.decode("utf-8"), object_pairs_hook=unique_keys)
    except ValueError as e:
        raise Error(f"the manifest of {image} is no valid JSON: {str(e)[:200]}")
    if not isinstance(manifest, dict):
        raise Error(f"the manifest of {image} is no JSON object")
    return digest, manifest


def registry_digest(image, user=None, password=None, opener=urllib.request.urlopen):
    """Digest of ghcr.io/<owner>/<name>:<tag>, None if the tag does not exist."""
    found = registry_manifest(image, user, password, opener)
    return found[0] if found else None


def registry_annotations(image, user=None, password=None, opener=urllib.request.urlopen):
    """Digest and annotations of the manifest (list) of an image tag in ghcr.io, None if the tag does not exist."""
    found = registry_manifest(image, user, password, opener, "GET")
    if found is None:
        return None
    digest, manifest = found
    annotations = manifest.get("annotations", {})
    if not isinstance(annotations, dict):
        raise Error(f"unexpected annotations of {image}")
    return {"digest": digest,
            "annotations": {k: v for k, v in annotations.items() if isinstance(k, str) and isinstance(v, str)}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("list", help="mailcow images and tags in docker-compose.yml as JSON")
    p.add_argument("--ref", help="git ref instead of the working tree")
    p = sub.add_parser("detect", help="images to build for base...head as JSON, fails on broken tag rules")
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p = sub.add_parser("version", help="version of the main component of a built image")
    p.add_argument("--name", required=True)
    p.add_argument("--image", required=True)
    p = sub.add_parser("check-version", help="fail if the tag of a component image does not match its version")
    p.add_argument("--name", required=True)
    p.add_argument("--image", required=True)
    p.add_argument("--tag", required=True)
    p = sub.add_parser("next-tag", help="tag for a rebuild")
    p.add_argument("--name", required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--version")
    p = sub.add_parser("set-tag", help="write a new tag into docker-compose.yml")
    p.add_argument("--name", required=True)
    p.add_argument("--tag", required=True)
    p = sub.add_parser("digest", help="digest of an image tag in ghcr.io as JSON, null if missing")
    p.add_argument("--image", required=True)
    p = sub.add_parser("next-release", help="name of the next revision release")
    p.add_argument("--latest", required=True)
    args = parser.parse_args(argv)
    repo = os.getcwd()

    try:
        if args.command == "list":
            text = git_show(repo, args.ref, COMPOSE) if args.ref else open(COMPOSE, encoding="utf-8").read()
            print(json.dumps(compose_images(text), sort_keys=True))
        elif args.command == "detect":
            builds, errors = detect(repo, args.base, args.head)
            print(json.dumps(builds))
            for error in errors:
                print(f"error: {error}", file=sys.stderr)
            return 1 if errors else 0
        elif args.command in ("version", "check-version"):
            valid(NAME_RE, args.name, "image name")
            if args.command == "check-version" and args.name not in COMPONENT_VERSIONS:
                print(f"{args.name} counts its own version")
                return 0
            dockerfile = None
            if "dockerfile" in COMPONENT_VERSIONS.get(args.name, {}):
                with open(f"{DOCKERFILES}/{args.name}/Dockerfile", encoding="utf-8") as f:
                    dockerfile = f.read()
            version = image_version(args.name, args.image, dockerfile)
            if args.command == "check-version":
                check_tag(args.name, args.tag, version)
            print(version)
        elif args.command == "next-tag":
            print(next_tag(args.name, args.tag, args.version))
        elif args.command == "set-tag":
            with open(COMPOSE, encoding="utf-8", newline="") as f:
                text = set_tag(f.read(), args.name, args.tag)
            with open(COMPOSE, "w", encoding="utf-8", newline="") as f:
                f.write(text)
        elif args.command == "digest":
            digest = registry_digest(args.image, os.environ.get("REGISTRY_USER"), os.environ.get("REGISTRY_PASSWORD"))
            print(json.dumps(digest))
        elif args.command == "next-release":
            print(next_release(args.latest))
    except (Error, OSError, ValueError, subprocess.TimeoutExpired) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
