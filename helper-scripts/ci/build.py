#!/usr/bin/env python3
"""Build steps of the maintenance CI (.github/workflows/maintenance_ci.yml).

plan      images a pull request needs, fails on broken tag rules and on tags that exist already
build     builds one image for one architecture and pushes it to ghcr.io/<owner>/ci (--load: local only)
manifest  joins both architectures of an image into one manifest list, --source annotates its sources
pull      pulls the tested images and tags them with their names from docker-compose.yml
latest    copies a manifest list of an image that is not in docker-compose.yml (backup) to its tag latest

External programs get argument lists, never a shell. Registry credentials come from
REGISTRY_USER and REGISTRY_PASSWORD, the owner from GITHUB_REPOSITORY.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import images  # noqa: E402

ARCHES = ("amd64", "arm64")
SHA_RE = re.compile(r"[0-9a-f]{40}")


class Error(Exception):
    pass


def valid(pattern, value, what):
    return images.valid(pattern, value, what)


def ci_repo(owner):
    return f"ghcr.io/{valid(images.NAME_RE, owner, 'owner')}/ci"


def plan(repo, base, head, owner, user=None, password=None, digest_of=images.registry_digest):
    """detect plus a check that no new tag exists in ghcr.io/<owner> yet."""
    builds, errors = images.detect(repo, base, head)
    for build in builds:
        final = f"ghcr.io/{valid(images.NAME_RE, owner, 'owner')}/{build['name']}:{build['tag']}"
        if digest_of(final, user, password) is not None:
            errors.append(f"{final} exists already, the pull request needs a new tag")
    return builds, errors


def contexts(root, name, names):
    """Shared build contexts below data/Dockerfiles that the Dockerfile uses, e.g. COPY --from=pm."""
    base = os.path.join(root, images.DOCKERFILES)
    with open(os.path.join(base, name, "Dockerfile"), encoding="utf-8") as f:
        dockerfile = f.read()
    dirs = [entry for entry in os.listdir(base) if os.path.isdir(os.path.join(base, entry))]
    return images.shared_contexts(dockerfile, dirs, names)


def context_dir(root, name):
    """data/Dockerfiles/<name> if it is a directory of the checkout, not a symlink."""
    path = f"{images.DOCKERFILES}/{valid(images.NAME_RE, name, 'build context')}"
    if not os.path.isdir(os.path.join(root, path)) \
            or os.path.realpath(os.path.join(root, path)) != os.path.join(os.path.realpath(root), path):
        raise Error(f"{path} is no directory of the checkout")
    return path


def build(root, name, arch, owner, sha, builder, run=subprocess.run, push=True):
    """Pushes the image by digest (OCI media types, manifest() annotates the list), or with push=False loads it."""
    valid(images.NAME_RE, name, "image name")
    valid(images.NAME_RE, builder, "builder")
    valid(SHA_RE, sha, "commit")
    if arch not in ARCHES:
        raise Error(f"unknown architecture: {arch!r}")
    with open(os.path.join(root, images.COMPOSE), encoding="utf-8") as f:
        names = images.compose_images(f.read())
    if name not in names and name not in images.IGNORED_DIRS:
        raise Error(f"{name} is no image in {images.COMPOSE}")
    target = f"{ci_repo(owner)}:{name}-{sha}-{arch}"
    path = context_dir(root, name)
    with tempfile.TemporaryDirectory() as tmp:
        metadata = os.path.join(tmp, "metadata.json")
        argv = ["docker", "buildx", "build", "--builder", builder, "--progress", "plain", "--pull", "--no-cache",
                "--provenance=false", "--platform", f"linux/{arch}", "--tag", target, "--metadata-file", metadata,
                "--output", "type=registry,oci-mediatypes=true" if push else "type=docker"]
        for context in contexts(root, name, names):
            argv += ["--build-context", f"{context}={context_dir(root, context)}"]
        argv.append(path)
        if run(argv, cwd=root).returncode != 0:
            raise Error(f"building {name} for {arch} failed")
        if not push:
            return {"name": name, "arch": arch, "image": target}
        with open(metadata, encoding="utf-8") as f:
            digest = json.load(f).get("containerimage.digest")
    return {"name": name, "arch": arch, "digest": valid(images.DIGEST_RE, digest, f"digest of {name} for {arch}")}


def manifest(name, tag, owner, sha, builds, user=None, password=None, run=images.run,
             manifest_of=images.registry_manifest, source=None):
    valid(images.NAME_RE, name, "image name")
    valid(images.TAG_RE, tag, f"tag of {name}")
    valid(SHA_RE, sha, "commit")
    annotate = []
    if source is not None:
        annotate = ["--annotation", f"index:{images.SOURCE_ANNOTATION}={valid(images.SOURCE_RE, source, 'source')}"]
    digests = {}
    for item in builds:
        if not isinstance(item, dict) or item.get("name") != name or item.get("arch") not in ARCHES \
                or item["arch"] in digests:
            raise Error(f"unexpected build result for {name}: {item!r}"[:300])
        digests[item["arch"]] = valid(images.DIGEST_RE, item.get("digest"), f"digest of {name}")
    if set(digests) != set(ARCHES):
        raise Error(f"{name} was built for {sorted(digests)}, expected {list(ARCHES)}")
    repo = ci_repo(owner)
    target = f"{repo}:{name}-{sha}"
    code, out = run(["docker", "buildx", "imagetools", "create", *annotate, "--tag", target,
                     *[f"{repo}@{digests[arch]}" for arch in ARCHES]], timeout=900)
    if code != 0:
        raise Error(f"creating {target} failed: {out.strip()[-500:]}")
    found = manifest_of(target, user, password, method="GET")
    if found is None:
        raise Error(f"{target} is missing after the push")
    digest, index = found
    check_list(target, index, digests, source)
    result = {"name": name, "tag": tag, "digest": digest, "amd64": f"{repo}@{digests['amd64']}"}
    if source is not None:
        result["source"] = source
    return result


def check_list(image, index, digests, source):
    """The list behind the tag has to hold exactly both builds and the annotation that manifest() set."""
    entries = index.get("manifests")
    found = {}
    for entry in entries if isinstance(entries, list) else []:
        platform = entry.get("platform") if isinstance(entry, dict) else None
        arch = platform.get("architecture") if isinstance(platform, dict) and platform.get("os") == "linux" else None
        if arch not in ARCHES or arch in found:
            raise Error(f"{image} is not the manifest list of the builds")
        found[arch] = entry.get("digest")
    if found != digests:
        raise Error(f"{image} is not the manifest list of the builds")
    annotations = index.get("annotations") or {}
    if not isinstance(annotations, dict) or annotations.get(images.SOURCE_ANNOTATION) != source:
        raise Error(f"{image} does not carry the annotation of its sources")


def read_images(path, digest):
    """images.json of a CI run whose sha256 the job images put out: [{"name", "tag", "digest", "amd64"}].

    amd64 is the image for the checks.
    """
    return image_list(images.read_sealed(path, digest), path)


def image_list(items, path):
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise Error(f"{path} is no image list")
    for item in items:
        valid(images.NAME_RE, item.get("name"), "image name")
        valid(images.TAG_RE, item.get("tag"), f"tag of {item['name']}")
        valid(images.DIGEST_RE, item.get("digest"), f"digest of {item['name']}")
    return items


def pull(items, owner, run=images.run):
    """docker compose then starts the tested images instead of pulling the tags."""
    repo = ci_repo(owner)
    for item in items:
        source = f"{repo}@{item['digest']}"
        local = f"{images.REGISTRY}/{item['name']}:{item['tag']}"
        for argv in (["docker", "pull", "--quiet", source], ["docker", "tag", source, local]):
            code, out = run(argv, timeout=1800)
            if code != 0:
                raise Error(f"{' '.join(argv[:2])} {source} failed: {out.strip()[-300:]}")
        print(f"{local} = {source}")


def latest(name, owner, digest, user=None, password=None, run=images.run, digest_of=images.registry_digest):
    """Copies ghcr.io/<owner>/ci@<digest> to ghcr.io/<owner>/<name>:latest for the images of their own workflows."""
    if name not in images.IGNORED_DIRS:
        raise Error(f"{name} has fixed tags in {images.COMPOSE}")
    valid(images.DIGEST_RE, digest, f"digest of {name}")
    final = f"ghcr.io/{valid(images.NAME_RE, owner, 'owner')}/{name}:latest"
    source = f"{ci_repo(owner)}@{digest}"
    code, out = run(["docker", "buildx", "imagetools", "create", "--tag", final, source], timeout=900)
    if code != 0:
        raise Error(f"copying {source} to {final} failed: {out.strip()[-500:]}")
    current = digest_of(final, user, password)
    if current != digest:
        raise Error(f"{final} has digest {current}, the build was {digest}")
    return final


def owner_from_env():
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    return valid(images.NAME_RE, repository.split("/")[0].lower(), "owner of GITHUB_REPOSITORY")


def write_github(name, text):
    path = os.environ.get(name)
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--base", required=True)
    p.add_argument("--head", required=True)
    p = sub.add_parser("build")
    p.add_argument("--name", required=True)
    p.add_argument("--arch", required=True)
    p.add_argument("--sha", required=True)
    p.add_argument("--builder", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--load", action="store_true", help="load the image into the local Docker instead of pushing it")
    p = sub.add_parser("manifest")
    p.add_argument("--name", required=True)
    p.add_argument("--tag", required=True)
    p.add_argument("--sha", required=True)
    p.add_argument("--source", help="fingerprint of the sources, see images.image_source")
    p.add_argument("--output", required=True)
    p.add_argument("builds", nargs="+", help="output files of build")
    p = sub.add_parser("pull")
    p.add_argument("--images", required=True)
    p.add_argument("--digest", required=True, help="sha256 of the image list")
    p = sub.add_parser("latest")
    p.add_argument("--name", required=True)
    p.add_argument("--digest", required=True, help="digest of the manifest list in ghcr.io/<owner>/ci")
    args = parser.parse_args(argv)
    root = os.getcwd()
    user, password = os.environ.get("REGISTRY_USER"), os.environ.get("REGISTRY_PASSWORD")

    try:
        owner = owner_from_env()
        if args.command == "plan":
            builds, errors = plan(root, args.base, args.head, owner, user, password)
            for error in errors:
                print(f"error: {error}", file=sys.stderr)
            if errors:
                return 1
            print(json.dumps(builds))
            write_github("GITHUB_OUTPUT", f"images={json.dumps(builds)}\ncount={len(builds)}\n")
            rows = "".join(f"| {b['name']} | {b['old'] or '-'} | {b['tag']} |\n" for b in builds)
            write_github("GITHUB_STEP_SUMMARY", "| Image | Published | New |\n|---|---|---|\n" + rows
                         if builds else "No image changes.\n")
        elif args.command == "build":
            result = build(root, args.name, args.arch, owner, args.sha, args.builder, push=not args.load)
            with open(args.output, "w", encoding="utf-8") as f:
                json.dump(result, f)
        elif args.command == "manifest":
            builds = []
            for path in args.builds:
                with open(path, encoding="utf-8") as f:
                    builds.append(json.load(f))
            result = manifest(args.name, args.tag, owner, args.sha, builds, user, password, source=args.source)
            with open(args.output, "w", encoding="utf-8") as f:
                json.dump(result, f)
            print(json.dumps(result))
        elif args.command == "pull":
            pull(read_images(args.images, args.digest), owner)
        elif args.command == "latest":
            print(f"{latest(args.name, owner, args.digest, user, password)} = {args.digest}")
    except (Error, images.Error, OSError, ValueError, subprocess.TimeoutExpired) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
