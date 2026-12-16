#!/usr/bin/env python3
"""Update bot of the maintenance workflows (.github/workflows/maintenance_updates.yml).

check    looks for patch versions, scans the published images and lists the images that need a test build
probe    builds one image fresh, scans it and reads the version of its component
collect  decides the content of the pull request maint/updates and what has to change on GitHub
apply    writes the branch maint/updates and opens, updates or closes the pull request

Patch versions come from Docker Hub, GitHub and the rspamd package pool. A published image is built again
when a fresh build fixes HIGH or CRITICAL vulnerabilities or brings a new version of its component.
Updates that staging carries already are left to the next release unless they fix CRITICAL findings.
The label "staging" moves the updates of the pull request to the pull request maint/updates-staging against staging,
and leaves its versions out for master until the next release.
External programs get argument lists, never a shell. Values from outside are checked against strict patterns,
GH_TOKEN is only sent to GitHub.
"""

import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build  # noqa: E402
import images  # noqa: E402
import publish  # noqa: E402
import vulns  # noqa: E402

BRANCH = "maint/updates"
TITLE = "[Maintenance] Component and security updates"
HOLD_LABEL = "hold"
STAGING = "staging"
STAGING_BRANCH = "maint/updates-staging"
STAGING_TITLE = "[Maintenance] Component and security updates for staging"
# Its docker-compose.yml, like the one of staging, names tags of later releases, the bot does not take them.
NIGHTLY = "nightly"
STATE_VERSION = 1
TRIVY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "trivy.sh")
TRIVY_DB = "ghcr.io/aquasecurity/trivy-db:2"
PROBE_REPO = "ghcr.io/mailcow-probe"
HUB_API = "https://hub.docker.com/v2/"
RSPAMD_POOL = "https://rspamd.com/apt-stable/pool/main/r/rspamd/"
HOUR = 3600
DAY = 24 * HOUR
MAX_BYTES = 8 * 1024 * 1024
MAX_NAMES = 2000
SHOWN_FINDINGS = 15
MAX_BODY = 60000

PATCH_RE = re.compile(r"(?P<minor>\d+\.\d+)\.(?P<patch>\d+)")
HUB_REPO_RE = re.compile(r"[a-z0-9][a-z0-9_-]*/[a-z0-9][a-z0-9._-]*")
HUB_REF_RE = re.compile(
    r"(?:(?P<namespace>[a-z0-9][a-z0-9_-]*)/)?(?P<name>[a-z0-9][a-z0-9._-]*):(?P<tag>[A-Za-z0-9_][A-Za-z0-9._-]{0,127})"
)
GITHUB_REPO_RE = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
PREFIX_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
CODENAME_RE = re.compile(r"[a-z]{1,32}")
LOOKUP_NAME_RE = re.compile(r"[A-Za-z0-9._~+-]{1,200}")
OTHER_IMAGE_RE = re.compile(
    r"\s*image:\s*(?P<repo>(?:[a-z0-9][a-z0-9_-]*/)?[a-z0-9][a-z0-9._-]*)"
    r":(?P<version>\d+\.\d+\.\d+)(?P<suffix>-[a-z][a-z0-9.]*)?\s*"
)
OTHER_TAG_RE = re.compile(r"(?P<version>\d+\.\d+\.\d+)(?P<suffix>-[a-z][a-z0-9.]*)?")
FROM_RE = re.compile(
    r"^[ \t]*FROM[ \t]+(?:--platform=\S+[ \t]+)?(?P<ref>\S+)(?:[ \t]+AS[ \t]+(?P<stage>\S+))?[ \t]*\r?$", re.I | re.M
)
FINDING_RE = re.compile(r"(?P<id>[A-Za-z0-9._:+/-]{1,100}) (?P<pkg>[A-Za-z0-9._:+/-]{1,100})")
CI_JOB_RE = re.compile(r"build (?P<build>[a-z0-9][a-z0-9._-]*) (?:amd64|arm64)|image (?P<image>[a-z0-9][a-z0-9._-]*)")
PATH_RE = re.compile(r"docker-compose\.yml|data/Dockerfiles/[a-z0-9][a-z0-9._-]*/Dockerfile")
REVIEWER_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}")
LABELS = {"clamd": "ClamAV", "dovecot": "Dovecot", "nginx": "nginx", "phpfpm": "PHP", "postfix": "Postfix",
          "postfix-tlspol": "postfix-tlspol", "rspamd": "rspamd", "sogo": "SOGo", "unbound": "Unbound"}


class Error(Exception):
    pass


def valid(pattern, value, what):
    return images.valid(pattern, value, what)


def http_get(url, opener=urllib.request.urlopen):
    request = urllib.request.Request(url, headers={"User-Agent": "mailcow-maintenance"})
    host = urllib.parse.urlsplit(url).netloc
    try:
        with opener(request, timeout=60) as response:
            data = response.read(MAX_BYTES + 1)
    except urllib.error.HTTPError as e:
        raise Error(f"{host} answered HTTP {e.code}")
    except OSError as e:
        raise Error(f"{host} is not reachable: {e}")
    if len(data) > MAX_BYTES:
        raise Error(f"the answer of {host} is too large")
    return data.decode("utf-8", errors="replace")


def hub_digest(ref, opener=urllib.request.urlopen):
    """Digest of an image on Docker Hub. A HEAD request does not count as a pull."""
    match = HUB_REF_RE.fullmatch(ref)
    if not match:
        raise Error(f"no image on Docker Hub: {ref!r}")
    repo = f"{match.group('namespace') or 'library'}/{match.group('name')}"
    query = urllib.parse.urlencode({"service": "registry.docker.io", "scope": f"repository:{repo}:pull"})
    try:
        token = json.loads(http_get(f"https://auth.docker.io/token?{query}", opener)).get("token")
    except (ValueError, AttributeError):
        token = None
    if not isinstance(token, str) or not token:
        raise Error(f"Docker Hub sent no token for {repo}")
    request = urllib.request.Request(
        f"https://registry-1.docker.io/v2/{repo}/manifests/{match.group('tag')}", method="HEAD",
        headers={"Accept": images.MANIFEST_TYPES, "User-Agent": "mailcow-maintenance"},
    )
    request.add_unredirected_header("Authorization", f"Bearer {token}")
    try:
        with opener(request, timeout=30) as response:
            digest = response.headers.get("Docker-Content-Digest")
    except urllib.error.HTTPError as e:
        raise Error(f"Docker Hub answered HTTP {e.code} for {ref}")
    except OSError as e:
        raise Error(f"Docker Hub is not reachable: {e}")
    return valid(images.DIGEST_RE, digest, f"digest of {ref}")


class Sources:
    """Tag and package names. Answers are kept in the state, a failed lookup uses the last known answer."""

    def __init__(self, state, gh=None, get=http_get, warn=None, offline=False):
        self.known = state["lookups"]
        self.gh = gh
        self.get = get
        self.warn = warn or (lambda text: None)
        self.offline = offline

    def names(self, key, fetch):
        if not self.offline:
            try:
                names = sorted({name for name in fetch() if isinstance(name, str) and LOOKUP_NAME_RE.fullmatch(name)})
                if len(names) > MAX_NAMES:
                    raise Error(f"more than {MAX_NAMES} names")
                self.known[key] = names
            except (Error, publish.Error, ValueError, KeyError, TypeError, AttributeError) as e:
                self.warn(f"{key}: {e}, the last known answer counts")
        return list(self.known.get(key, []))

    def hub(self, repo, prefix):
        valid(HUB_REPO_RE, repo, "Docker Hub repository")
        valid(PREFIX_RE, prefix, "tag prefix")

        def fetch():
            namespace, name = repo.split("/")
            url = f"{HUB_API}namespaces/{namespace}/repositories/{name}/tags?" + urllib.parse.urlencode(
                {"page_size": 100, "name": prefix})
            found = []
            for _ in range(20):
                data = json.loads(self.get(url))
                found += [item.get("name") for item in data.get("results") or [] if isinstance(item, dict)]
                url = data.get("next")
                if not url:
                    return [name for name in found if isinstance(name, str) and name.startswith(prefix)]
                if not isinstance(url, str) or not url.startswith(HUB_API):
                    raise Error("unexpected link to the next page")
            raise Error("more than 20 pages")

        return self.names(f"hub {repo} {prefix}", fetch)

    def github(self, repo, prefix):
        valid(GITHUB_REPO_RE, repo, "GitHub repository")
        valid(PREFIX_RE, prefix, "tag prefix")

        def fetch():
            refs = self.gh.paginate(f"{publish.API}/repos/{repo}/git/matching-refs/tags/{urllib.parse.quote(prefix)}")
            return [ref["ref"][len("refs/tags/"):] for ref in refs
                    if isinstance(ref, dict) and str(ref.get("ref", "")).startswith("refs/tags/")]

        return self.names(f"github {repo} {prefix}", fetch)

    def rspamd(self, codename):
        valid(CODENAME_RE, codename, "codename")
        pattern = rf"rspamd_[0-9][A-Za-z0-9.~+-]*~{codename}_(?:amd64|arm64)\.deb"
        return self.names(f"rspamd {codename}", lambda: re.findall(pattern, self.get(RSPAMD_POOL)))


def dockerfile(name):
    return f"{images.DOCKERFILES}/{name}/Dockerfile"


def one_line(text, pattern, what):
    matches = list(re.finditer(rf"(?m)^{pattern}\r?$", text))
    if len(matches) != 1:
        raise Error(f"{what}: expected one line {pattern}, found {len(matches)}")
    return matches[0]


def minor_prefix(version):
    match = PATCH_RE.fullmatch(version)
    if not match:
        raise Error(f"no version x.y.z: {version!r}")
    return match.group("minor") + "."


def matching(names, pattern, prefix):
    regex = re.compile(pattern.replace("PREFIX", re.escape(prefix)))
    return [match.group(1) for match in map(regex.fullmatch, names) if match]


def newest_patch(current, versions):
    """Highest version with the major.minor of current and a higher patch, None if there is none."""
    match = PATCH_RE.fullmatch(current)
    if not match:
        return None
    best, best_patch = None, int(match.group("patch"))
    for version in versions:
        found = PATCH_RE.fullmatch(version)
        if found and found.group("minor") == match.group("minor") and int(found.group("patch")) > best_patch:
            best, best_patch = version, int(found.group("patch"))
    return best


def pin(files, name, pattern, names, tag_pattern, label):
    """Patch update of a version pinned in one line of a Dockerfile."""
    path = dockerfile(name)
    text = files[path]
    match = one_line(text, pattern, path)
    current = match.group(1)
    prefix = minor_prefix(current)
    new = newest_patch(current, matching(names(prefix), tag_pattern, prefix))
    if new is None:
        return None
    return {"version": new, "files": {path: text[:match.start(1)] + new + text[match.end(1):]}, "reason": f"{label} {new}"}


def pin_nginx(files, src):
    return pin(files, "nginx", r"FROM nginx:(\d+\.\d+\.\d+)-alpine", lambda p: src.hub("library/nginx", p),
               r"(PREFIX\d+)-alpine", "nginx")


def pin_clamd(files, src):
    return pin(files, "clamd", r"ENV CLAMD_VERSION=(\d+\.\d+\.\d+)",
               lambda p: src.github("Cisco-Talos/clamav", "clamav-" + p), r"clamav-(PREFIX\d+)", "ClamAV")


def pin_postfix_tlspol(files, src):
    return pin(files, "postfix-tlspol", r"[ \t]+VERSION=(\d+\.\d+\.\d+)",
               lambda p: src.github("Zuplu/postfix-tlspol", "v" + p), r"v(PREFIX\d+)", "postfix-tlspol")


def pin_sogo(files, src):
    """SOGo and SOPE go together, a version needs both tags."""
    path = dockerfile("sogo")
    text = files[path]
    sogo = one_line(text, r"ARG SOGO_VERSION=SOGo-(\d+\.\d+\.\d+)", path).group(1)
    sope = one_line(text, r"ARG SOPE_VERSION=SOPE-(\d+\.\d+\.\d+)", path).group(1)
    prefix = minor_prefix(sogo)
    both = set(matching(src.github("Alinto/sogo", "SOGo-" + prefix), r"SOGo-(PREFIX\d+)", prefix)) & \
        set(matching(src.github("Alinto/sope", "SOPE-" + prefix), r"SOPE-(PREFIX\d+)", prefix))
    new = newest_patch(sogo, both)
    if new is None:
        return None
    for project, old in (("SOGo", sogo), ("SOPE", sope)):
        text = re.sub(rf"\b{project}-{re.escape(old)}(?![\d.])", f"{project}-{new}", text)
    return {"version": new, "files": {path: text}, "reason": f"SOGo and SOPE {new}"}


def pin_rspamd(files, src):
    """The package of a version has to exist for amd64 and arm64."""
    path = dockerfile("rspamd")
    text = files[path]
    match = one_line(text, r"ARG RSPAMD_VER=(rspamd_\d+\.\d+\.\d+-\d+~[0-9a-f]+)", path)
    current = re.match(r"rspamd_(\d+\.\d+\.\d+)-", match.group(1)).group(1)
    codename = one_line(text, r"ARG CODENAME=([a-z]+)", path).group(1)
    prefix = minor_prefix(current)
    package = re.compile(rf"rspamd_(?P<version>{re.escape(prefix)}\d+)-(?P<release>\d+)~(?P<commit>[0-9a-f]+)"
                         rf"~{codename}_(?P<arch>amd64|arm64)\.deb")
    builds = {}
    for name in src.rspamd(codename):
        found = package.fullmatch(name)
        if found:
            key = (found.group("version"), int(found.group("release")), found.group("commit"))
            builds.setdefault(key, set()).add(found.group("arch"))
    complete = [key for key, arches in builds.items() if arches == {"amd64", "arm64"}]
    new = newest_patch(current, {key[0] for key in complete})
    if new is None:
        return None
    _, release, commit = max(key for key in complete if key[0] == new)
    value = f"rspamd_{new}-{release}~{commit}"
    return {"version": new, "files": {path: text[:match.start(1)] + value + text[match.end(1):]}, "reason": f"rspamd {new}"}


PINS = {"clamd": pin_clamd, "nginx": pin_nginx, "postfix-tlspol": pin_postfix_tlspol, "rspamd": pin_rspamd,
        "sogo": pin_sogo}


def other_updates(compose, src):
    """Patch versions of the images in docker-compose.yml that are not ours, e.g. mariadb or redis."""
    found = {}
    for line in compose.splitlines():
        match = OTHER_IMAGE_RE.fullmatch(line)
        if not match:
            continue
        repo, version, suffix = match.group("repo"), match.group("version"), match.group("suffix") or ""
        prefix = minor_prefix(version)
        names = src.hub(repo if "/" in repo else f"library/{repo}", prefix)
        new = newest_patch(version, matching(names, rf"(PREFIX\d+){re.escape(suffix)}", prefix))
        if new:
            found[repo] = {"old": version + suffix, "new": new + suffix}
    return found


def set_other(compose, repo, old, new):
    pattern = rf"(?m)^(?P<head>[ \t]*image:[ \t]*){re.escape(repo)}:{re.escape(old)}(?P<tail>[ \t]*\r?)$"
    matches = list(re.finditer(pattern, compose))
    if len(matches) != 1:
        raise Error(f"{repo}:{old} found {len(matches)} times in {images.COMPOSE}, expected once")
    match = matches[0]
    return compose[:match.start()] + f"{match.group('head')}{repo}:{new}{match.group('tail')}" + compose[match.end():]


def base_refs(text):
    """Images in FROM lines, without build stages."""
    refs, stages = [], set()
    for match in FROM_RE.finditer(text):
        ref = match.group("ref")
        if ref.lower() not in stages and ref.lower() != "scratch" and "$" not in ref and ref not in refs:
            refs.append(ref)
        if match.group("stage"):
            stages.add(match.group("stage").lower())
    return refs


def scan(image, run=images.run):
    """Fixable HIGH and CRITICAL findings of an image: {"<id> <package>": severity}."""
    with tempfile.TemporaryDirectory() as tmp:
        report = os.path.join(tmp, "report.json")
        code, out = run([TRIVY, image, report], timeout=3600)
        if code != 0:
            raise Error(f"scanning {image} failed: {out.strip()[-500:]}")
        return vulns.severities(vulns.load(report))


def scan_published(name, digest, run=images.run, scan_image=scan):
    image = f"{images.REGISTRY}/{valid(images.NAME_RE, name, 'image name')}@{valid(images.DIGEST_RE, digest, 'digest')}"
    present = run(["docker", "image", "inspect", image])[0] == 0
    try:
        return scan_image(image, run)
    finally:
        if not present:
            run(["docker", "image", "rm", image])


def trivy_db(now, digest_of=images.registry_digest):
    """Version of the Trivy database. Without an answer every six hours count as a new one."""
    try:
        digest = digest_of(TRIVY_DB)
    except (images.Error, OSError, ValueError):
        digest = None
    return digest or f"epoch-{now // (6 * HOUR)}"


def new_state():
    return {"version": STATE_VERSION, "lookups": {}, "scans": {}, "probes": {}, "probe_errors": {}, "dropped": {},
            "left": {}}


def findings(value):
    if not isinstance(value, dict):
        raise Error("unexpected findings")
    return {key: severity for key, severity in value.items()
            if isinstance(key, str) and len(key) <= 201 and severity in vulns.SEVERITIES}


def bases_ok(bases):
    return isinstance(bases, dict) and all(
        isinstance(ref, str) and (digest is None or (isinstance(digest, str) and images.DIGEST_RE.fullmatch(digest)))
        for ref, digest in bases.items())


def clean_state(data, now):
    """Only well-formed entries of a saved state survive, anything else is looked up again."""
    state = new_state()
    if not isinstance(data, dict) or data.get("version") != STATE_VERSION:
        return state
    checks = {
        "lookups": lambda v: isinstance(v, list) and all(isinstance(n, str) and LOOKUP_NAME_RE.fullmatch(n) for n in v),
        "scans": lambda v: isinstance(v.get("digest"), str) and isinstance(v.get("db"), str)
        and findings(v.get("fixable")) == v.get("fixable"),
        "probes": lambda v: isinstance(v.get("time"), int) and v["time"] <= now
        and isinstance(v.get("published"), str) and bases_ok(v.get("bases"))
        and isinstance(v.get("published_fixable"), list) and all(isinstance(key, str) for key in v["published_fixable"])
        and findings(v.get("fixable")) == v.get("fixable")
        and (v.get("version") is None or images.VERSION_RE.fullmatch(str(v.get("version"))) is not None),
        "probe_errors": lambda v: isinstance(v.get("time"), int) and v["time"] <= now
        and isinstance(v.get("published"), str),
        "dropped": lambda v: isinstance(v.get("until"), int) and v["until"] <= now + DAY
        and isinstance(v.get("tag"), str) and images.TAG_RE.fullmatch(v["tag"]) is not None,
        "left": lambda v: type(v.get("pull")) is int and v["pull"] > 0
        and all(isinstance(v.get(key), str) and images.TAG_RE.fullmatch(v[key]) for key in ("from", "to")),
    }
    for kind, check in checks.items():
        entries = data.get(kind)
        if not isinstance(entries, dict):
            continue
        for key, value in entries.items():
            try:
                if isinstance(key, str) and (kind == "lookups" or isinstance(value, dict)) and check(value):
                    state[kind][key] = value
            except Error:
                continue
    return state


def load_state(path, now):
    try:
        with open(path, encoding="utf-8") as f:
            return clean_state(json.load(f), now)
    except (OSError, ValueError):
        return new_state()


def state_hash(state):
    return hashlib.sha256(json.dumps(state, sort_keys=True).encode()).hexdigest()


def published_fixable(state, name, digest):
    entry = state["scans"].get(name) or {}
    if entry.get("digest") != digest:
        return {}
    return entry.get("fixable") or {}


def need_probe(state, name, info, now):
    """A test build is due once a day, at once for a new published or base image and for new findings.

    Packages without a pinned version, e.g. unbound from Alpine edge, only show up in a fresh build.
    """
    error = state["probe_errors"].get(name)
    if error and error["published"] == info["digest"] and now - error["time"] < DAY:
        return False
    probe = state["probes"].get(name)
    if not probe or probe["published"] != info["digest"] or now - probe["time"] >= DAY:
        return True
    old = probe["bases"]
    if set(old) != set(info["bases"]) or any(
            digest and old.get(ref) and digest != old[ref] for ref, digest in info["bases"].items()):
        return True
    return bool(set(published_fixable(state, name, info["digest"])) - set(probe["published_fixable"]))


def read_files(root):
    """docker-compose.yml and the Dockerfiles of its mailcow images, with their line endings."""
    with open(os.path.join(root, images.COMPOSE), encoding="utf-8", newline="") as f:
        files = {images.COMPOSE: f.read()}
    for name in sorted(images.compose_images(files[images.COMPOSE])):
        with open(os.path.join(root, dockerfile(name)), encoding="utf-8", newline="") as f:
            files[dockerfile(name)] = f.read()
    return files


def check(root, state, gh, now, run=images.run, digest_of=images.registry_digest, base_digest=hub_digest,
          get=http_get, scan_image=scan, warn=print):
    """Refreshes the lookups and scans in state. Returns the published images and the images to build fresh."""
    master = valid(publish.SHA_RE, images.git(root, "rev-parse", "HEAD").strip(), "master commit")
    files = read_files(root)
    tags = images.compose_images(files[images.COMPOSE])
    src = Sources(state, gh, get, warn)
    for name, function in PINS.items():
        if name in tags:
            try:
                function(files, src)
            except (Error, images.Error) as e:
                warn(f"{name}: {e}")
    other_updates(files[images.COMPOSE], src)

    db = trivy_db(now, digest_of)
    known = {}
    for probe in state["probes"].values():
        known.update({ref: digest for ref, digest in probe["bases"].items() if digest})
    bases_seen, info = {}, {}
    for name, tag in sorted(tags.items()):
        try:
            digest = digest_of(f"{images.REGISTRY}/{name}:{tag}")
        except (images.Error, OSError, ValueError) as e:
            warn(f"{images.REGISTRY}/{name}:{tag}: {e}")
            continue
        if digest is None:
            warn(f"{images.REGISTRY}/{name}:{tag} is not published")
            continue
        bases = {}
        for ref in base_refs(files[dockerfile(name)]):
            if ref not in bases_seen:
                bases_seen[ref] = None
                if HUB_REF_RE.fullmatch(ref):
                    try:
                        bases_seen[ref] = base_digest(ref)
                    except (Error, images.Error) as e:
                        warn(f"base image {ref}: {e}")
                        bases_seen[ref] = known.get(ref)
            bases[ref] = bases_seen[ref]
        entry = state["scans"].get(name)
        if not entry or entry["digest"] != digest or entry["db"] != db:
            try:
                state["scans"][name] = {"digest": digest, "db": db,
                                        "fixable": scan_published(name, digest, run, scan_image)}
            except (Error, images.Error, OSError, ValueError, subprocess.TimeoutExpired) as e:
                warn(str(e))
        info[name] = {"tag": tag, "digest": digest, "bases": bases}
    probe = [name for name in sorted(info) if need_probe(state, name, info[name], now)]
    return {"master": master, "time": now, "db": db, "images": info, "probe": probe}


def probe(root, name, run=images.run, scan_image=scan):
    """Fresh build of an image from this checkout, its findings and the version of its component."""
    valid(images.NAME_RE, name, "image name")
    with open(os.path.join(root, images.COMPOSE), encoding="utf-8") as f:
        tags = images.compose_images(f.read())
    if name not in tags:
        raise Error(f"{name} is no image in {images.COMPOSE}")
    base = os.path.join(os.path.abspath(root), images.DOCKERFILES)
    image = f"{PROBE_REPO}/{name}:probe"
    argv = ["docker", "build", "--pull", "--no-cache", "--load", "--tag", image]
    for context in build.contexts(root, name, tags):
        argv += ["--build-context", f"{context}={os.path.join(base, context)}"]
    argv.append(os.path.join(base, name))
    code, out = run(argv, timeout=7200)
    if code != 0:
        raise Error(f"building {name} failed: {out.strip()[-3000:]}")
    try:
        fixable = scan_image(image, run)
        version = None
        if name in images.COMPONENT_VERSIONS:
            text = None
            if "dockerfile" in images.COMPONENT_VERSIONS[name]:
                with open(os.path.join(root, dockerfile(name)), encoding="utf-8") as f:
                    text = f.read()
            version = images.image_version(name, image, text)
    finally:
        run(["docker", "image", "rm", image])
    return {"name": name, "version": version, "fixable": fixable}


def rebuild(name, info, state):
    """A fresh build is better: it fixes findings of the published image or brings a newer version of the component.

    Only findings the test build was checked against count as fixed. A fresh build with an older version is no option.
    """
    probe = state["probes"].get(name)
    if not info or not probe or probe["published"] != info["digest"]:
        return None
    version = probe.get("version")
    new_version = False
    if name in images.COMPONENT_VERSIONS:
        built, published = images.version_key(version), images.version_key(images.tag_version(info["tag"]))
        if not built or not published or built < published:
            return None
        new_version = built > published
    fixed = {key: severity for key, severity in published_fixable(state, name, info["digest"]).items()
             if key in probe["published_fixable"] and key not in probe["fixable"]}
    better = bool(fixed) and len(probe["fixable"]) < len(probe["published_fixable"])
    if not better and not new_version:
        return None
    return {"version": version, "new_version": new_version, "fixed": fixed if better else {}}


def free_tag(name, old, version, digest_of=images.registry_digest, reserved=()):
    """Next tag that is neither in ghcr.io nor reserved. Tags of an aborted publish stay unused."""
    tag = images.next_tag(name, old, version)
    for _ in range(10):
        if tag not in reserved and digest_of(f"{images.REGISTRY}/{name}:{tag}") is None:
            return tag
        tag = images.next_tag(name, tag, version)
    raise Error(f"no free tag for {images.REGISTRY}/{name} up to {tag}")


def count_text(found):
    critical = sum(1 for severity in found.values() if severity == "CRITICAL")
    parts = [f"{critical} critical" if critical else "", f"{len(found) - critical} high" if len(found) > critical else ""]
    return " and ".join(part for part in parts if part) or "nothing"


def carries(staged, new):
    """A version in staging covers a new one: the same version or a later patch of the same minor version."""
    have, want = images.version_key(staged), images.version_key(new)
    return bool(have and want and have[:2] == want[:2] and have >= want)


def other_carries(staged, new):
    have, want = OTHER_TAG_RE.fullmatch(staged), OTHER_TAG_RE.fullmatch(new)
    return bool(have and want and have.group("suffix") == want.group("suffix")
                and carries(have.group("version"), want.group("version")))


def staged_tag(carried, repo, test):
    for refs, who in carried:
        tag = refs.get(repo)
        if tag and test(tag):
            return f"{who} {tag}"
    return None


def plan_items(files, data, state, src, digest_of=images.registry_digest, warn=print, reserved=None, carried=(),
               only=None):
    """Items of the pull request, the changed files, the images held back after a failed CI build and the updates
    left to staging.

    carried lists pairs of image references and who has them: staging, the open pull request against staging and
    the updates the label staging left to the next release. An update they carry comes with the next release,
    unless it fixes CRITICAL findings: the same or a later patch version, and for a fresh build of the same version
    a newer tag. only limits the plan to these images.
    A fresh build only counts while the compose file still uses the published image the bot tested.
    """
    reserved = reserved or {}
    compose = files[images.COMPOSE]
    tags = images.compose_images(compose)
    current = dict(files)
    items, held, skipped = [], [], []

    def hold(name):
        entry = state["dropped"][name]
        held.append({"image": f"{images.REGISTRY}/{name}", "tag": entry["tag"], "until": entry["until"]})

    for name in sorted(tags):
        image = f"{images.REGISTRY}/{name}"
        if only is not None and image not in only:
            continue
        update, better = None, None
        if name in PINS:
            try:
                update = PINS[name](files, src)
            except (Error, images.Error) as e:
                warn(f"{name}: {e}")
        info = data["images"].get(name)
        if not update and info and info["tag"] == tags[name]:
            better = rebuild(name, info, state)
        if update:
            version, reasons, fixed = update["version"], [update["reason"]], {}
        elif better:
            version, reasons, fixed = better["version"], [], better["fixed"]
            if better["new_version"]:
                reasons.append(f"{LABELS.get(name, name)} {version} in a fresh build")
            if fixed:
                reasons.append(f"fixes {count_text(fixed)}")
        else:
            if name in state["dropped"]:
                hold(name)
            continue
        if "CRITICAL" not in fixed.values():
            if update or better["new_version"]:
                staged = staged_tag(carried, image, lambda tag: carries(images.tag_version(tag), version))
            else:
                staged = staged_tag(carried, image, lambda tag: images.newer_tag(tag, tags[name]))
            if staged:
                skipped.append({"image": image, "why": "; ".join(reasons), "carried": staged})
                continue
        try:
            tag = free_tag(name, tags[name], version, digest_of, reserved.get(name, ()))
        except (Error, images.Error, OSError, ValueError) as e:
            warn(f"{name}: {e}")
            continue
        if (state["dropped"].get(name) or {}).get("tag") == tag:
            hold(name)
            continue
        if update:
            current.update(update["files"])
        current[images.COMPOSE] = images.set_tag(current[images.COMPOSE], name, tag)
        items.append({"image": image, "old": tags[name], "new": tag, "reasons": reasons, "fixed": fixed})
    for repo, update in sorted(other_updates(compose, src).items()):
        if only is not None and repo not in only:
            continue
        staged = staged_tag(carried, repo, lambda tag: other_carries(tag, update["new"]))
        if staged:
            skipped.append({"image": repo, "why": f"patch version {update['new']}", "carried": staged})
            continue
        current[images.COMPOSE] = set_other(current[images.COMPOSE], repo, update["old"], update["new"])
        items.append({"image": repo, "old": update["old"], "new": update["new"], "reasons": ["patch version"],
                      "fixed": {}})
    changed = {path: text for path, text in current.items() if text != files[path]}
    return items, changed, held, skipped


def utc(timestamp):
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(timestamp))


def findings_text(found):
    shown = []
    for key in sorted(found, key=lambda k: (found[k] != "CRITICAL", k)):
        match = FINDING_RE.fullmatch(key)
        if match:
            shown.append(f"{match.group('id')} ({match.group('pkg')})")
        if len(shown) == SHOWN_FINDINGS:
            break
    rest = len(found) - len(shown)
    return ", ".join(shown) + (f" and {rest} more" if rest else "")


def item_lines(items):
    fixed = {}
    for item in items:
        fixed.update({f"{item['image']} {key}": severity for key, severity in item["fixed"].items()})
    lines = []
    if fixed:
        lines += [f"**Fixes {count_text(fixed)} vulnerabilities** "
                  "(Trivy, fixable HIGH and CRITICAL findings of the published images, amd64).", ""]
    lines += ["| Image | Now | New | Why |", "|---|---|---|---|"]
    lines += [f"| {item['image']} | {item['old']} | {item['new']} | {'; '.join(item['reasons'])} |" for item in items]
    details = [f"- {item['image']}: {findings_text(item['fixed'])}" for item in items if item["fixed"]]
    if details:
        lines += ["", "Fixed findings:"] + details
    return lines


def render_body(items, held, ci_failed=False, skipped=()):
    lines = ["Collected by the maintenance bot (`.github/workflows/maintenance_updates.yml`), "
             "see `.github/MAINTENANCE.md`.", ""]
    if ci_failed:
        lines += ["**The last CI run failed outside the image builds** (for example the stack test), the bot cannot "
                  "tell which update caused it. Re-run the failed jobs, or set the label `hold` and push a fix.", ""]
    lines += item_lines(items)
    if held:
        lines += ["", "Left out after a failed CI build:"]
        lines += [f"- {entry['image']}:{entry['tag']}, next try after {utc(entry['until'])}" for entry in held]
    if skipped:
        lines += ["", "Left to staging, they come with the next release:"]
        lines += [f"- {entry['image']}: {entry['why']}, {entry['carried']}" for entry in skipped]
    lines += ["", "Approve to publish (role maintain or admin). Until then the bot adds new updates every hour.",
              "The label `hold` stops the bot, for example before pushing a fix by hand. "
              "The label `staging` moves the updates to the next release."]
    return ("\n".join(lines) + "\n")[:MAX_BODY]


def staging_body(items):
    lines = ["Updates of the maintenance bot, moved here from its pull request against master with the label "
             "`staging` (see `.github/MAINTENANCE.md`). They come with the next release, "
             "`staging_images.yml` builds the images after the merge.", ""]
    lines += item_lines(items)
    lines += ["", "When the label `staging` moves more updates, the bot writes this branch anew on top of `staging`. "
              "The label `hold` stops that."]
    return ("\n".join(lines) + "\n")[:MAX_BODY]


def close_comment(held, skipped=()):
    parts = []
    if held:
        parts.append("The remaining updates failed in the CI and are left out until "
                     f"{utc(min(entry['until'] for entry in held))}, a new pull request follows then.")
    if skipped:
        parts.append("Staging brings the other updates with the next release." if held else
                     "Nothing left to update for master, staging brings the remaining updates with the next release.")
    return " ".join(parts) or "Nothing left to update, master has everything of this pull request."


def commit_message(items, title=TITLE):
    lines = [title, ""] + [f"- {item['image']} {item['old']} -> {item['new']}: {'; '.join(item['reasons'])}"
                           for item in items]
    return "\n".join(lines) + "\n"


def blob_sha(text):
    data = text.encode("utf-8")
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def current_pull(gh, branch=BRANCH, base=publish.BASE_BRANCH):
    owner = gh.repo.split("/")[0]
    query = urllib.parse.urlencode({"state": "open", "base": base, "head": f"{owner}:{branch}"})
    for pull in gh.paginate(f"/pulls?{query}"):
        head = pull.get("head") or {}
        if head.get("ref") == branch and (head.get("repo") or {}).get("full_name") == gh.repo \
                and (pull.get("base") or {}).get("ref") == base:
            return pull
    return None


def labels_of(pull):
    return {label.get("name") for label in pull.get("labels") or [] if isinstance(label, dict)}


def bot_commit(gh, branch, sha):
    """Whether the bot made the last push to branch and it brought sha."""
    query = urllib.parse.urlencode({"ref": f"refs/heads/{branch}", "direction": "desc", "per_page": 1})
    pushes = gh.get(f"/activity?{query}")
    latest = pushes[0] if isinstance(pushes, list) and pushes and isinstance(pushes[0], dict) else {}
    return gh.bot is not None and latest.get("after") == sha and (latest.get("actor") or {}).get("login") == gh.bot


def frozen(gh, pull):
    """Why the bot has to leave a pull request alone, None if it may change it.

    Approvals only count on a pull request against master that stays there.
    """
    if pull.get("draft"):
        return "draft"
    labels = labels_of(pull)
    if HOLD_LABEL in labels:
        return f"label {HOLD_LABEL}"
    head = valid(publish.SHA_RE, pull["head"]["sha"], "head commit")
    if pull["base"]["ref"] == publish.BASE_BRANCH and publish.STAGING_LABEL not in labels:
        latest = {}
        for review in gh.paginate(f"/pulls/{pull['number']}/reviews"):
            login = (review.get("user") or {}).get("login")
            if login and review.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
                latest[login] = review
        checker = publish.Check(gh)
        for login, review in sorted(latest.items()):
            if review["state"] == "APPROVED" and review.get("commit_id") == head and checker.maintainer(login):
                return f"approved by {login}"
    if not bot_commit(gh, pull["head"]["ref"], head):
        return "the last commit was pushed by hand"
    return None


def changed_images(gh, pull):
    """{repository: {"from": tag, "to": tag}} of the images the commit of the bot on a pull request changes."""
    head = valid(publish.SHA_RE, pull["head"]["sha"], "head commit")
    parents = gh.get(f"/commits/{head}").get("parents") or []
    if len(parents) != 1 or not isinstance(parents[0], dict):
        raise Error(f"the head of #{pull['number']} is no single commit of the bot")
    parent = valid(publish.SHA_RE, parents[0].get("sha"), "parent commit")
    old, new = (publish.compose_refs(compose_at(gh, ref) or "") for ref in (parent, head))
    return {repo: {"from": old.get(repo), "to": new.get(repo)}
            for repo in set(old) | set(new) if old.get(repo) != new.get(repo)}


def left_refs(gh, state, master_refs):
    """{pull request: {repository: tag}} of the updates the label staging left to the next release.

    They stay left while master uses the tag it had then and their pull request stays closed with the label.
    """
    kept, left = {}, {}
    for repo, entry in sorted(state["left"].items()):
        number = entry["pull"]
        if master_refs.get(repo) == entry["from"] and number not in kept:
            status, pull, _ = gh.request("GET", f"/pulls/{number}")
            kept[number] = status == 200 and isinstance(pull, dict) and pull.get("state") == "closed" \
                and not pull.get("merged_at") and publish.STAGING_LABEL in labels_of(pull)
        if master_refs.get(repo) == entry["from"] and kept[number]:
            left.setdefault(number, {})[repo] = entry["to"]
        else:
            del state["left"][repo]
    return left


def compose_at(gh, ref):
    """docker-compose.yml of a branch or commit on GitHub, None if the ref does not exist."""
    status, data, _ = gh.request("GET", f"/contents/{images.COMPOSE}?" + urllib.parse.urlencode({"ref": ref}))
    if status == 404:
        return None
    if status != 200 or not isinstance(data, dict) or data.get("encoding") != "base64":
        raise Error(f"GitHub sent no {images.COMPOSE} for {ref}")
    return base64.b64decode(data["content"]).decode("utf-8")


def refs_at(gh, ref, warn=print):
    """Image references in docker-compose.yml of a branch or commit on GitHub, empty if it cannot be read."""
    try:
        return publish.compose_refs(compose_at(gh, ref) or "")
    except (Error, publish.Error, ValueError, KeyError) as e:
        warn(f"tags of {ref}: {e}")
        return {}


def mailcow_tags(*all_refs):
    """{name: tags} of the mailcow images in compose references, they belong to later releases."""
    tags = {}
    for refs in all_refs:
        for repo, tag in refs.items():
            if repo.startswith(images.REGISTRY + "/"):
                tags.setdefault(repo[len(images.REGISTRY) + 1:], set()).add(tag)
    return tags


def failed_images(gh, head, branch):
    """Images whose build or check failed in the last CI run of head, and whether a job of no image failed."""
    latest = publish.ci_run(gh, head, branch)
    if latest is None or latest.get("status") != "completed" or latest.get("conclusion") != "failure":
        return set(), False
    names, other = set(), False
    for job in gh.paginate(f"/actions/runs/{int(latest['id'])}/jobs", key="jobs"):
        if job.get("conclusion") != "failure":
            continue
        match = CI_JOB_RE.fullmatch(str(job.get("name", "")))
        if match:
            names.add(match.group("build") or match.group("image"))
        else:
            other = True
    return names, other


def drop_failed(gh, pull, state, now):
    """Leaves images out for a day whose CI build failed. Their next test build reads the version again.

    Returns the images left out and whether the CI failed without naming an image (stack test, unit tests).
    """
    head = valid(publish.SHA_RE, pull["head"]["sha"], "head commit")
    names, other = failed_images(gh, head, valid(publish.BRANCH_RE, pull["head"]["ref"], "head branch"))
    if not names:
        return [], other
    tags = images.compose_images(compose_at(gh, head) or "")
    dropped = []
    for name in sorted(names):
        tag = tags.get(name)
        if not tag or (state["dropped"].get(name) or {}).get("tag") == tag:
            continue
        state["dropped"][name] = {"tag": tag, "until": now + DAY}
        state["probes"].pop(name, None)
        dropped.append(name)
    return dropped, False


def branch_state(gh, base, branch=BRANCH):
    status, data, _ = gh.request("GET", f"/git/ref/heads/{branch}")
    if status == 404:
        return None
    if status != 200:
        raise Error(f"GitHub answered {status} for {branch}")
    head = valid(publish.SHA_RE, data["object"]["sha"], f"head of {branch}")
    status, compare, _ = gh.request("GET", f"/compare/{base}...{head}")
    if status != 200 or not isinstance(compare, dict):
        return {"head": head, "based": False, "files": {}}
    based = (compare.get("merge_base_commit") or {}).get("sha") == base and compare.get("behind_by") == 0
    files = {item.get("filename"): item.get("sha") for item in compare.get("files") or []}
    return {"head": head, "based": based, "files": files}


def file_mode(root, path):
    out = images.git(root, "ls-files", "-s", "--", path).split()
    if not out or out[0] not in ("100644", "100755"):
        raise Error(f"{path} is no regular file in git")
    return out[0]


def normalized(text):
    return (text or "").replace("\r\n", "\n").strip()


def move_plan(staging_root, data, state, gh, pull, digest_of, warn):
    """Plan to move the updates of the pull request against master to the pull request against staging.

    The commit on top of staging holds the images of both pull requests, worked out again against staging.
    A fresh build only moves while staging still uses the published tag, otherwise staging builds the image anyway.
    """
    number = pull["number"]
    plan = {"action": "none", "master": data["master"], "items": [], "title": STAGING_TITLE, "body": ""}
    target = current_pull(gh, STAGING_BRANCH, STAGING)
    moved = changed_images(gh, pull)
    names = set(moved)
    if target:
        reason = frozen(gh, target)
        if reason:
            plan["reason"] = f"#{number} waits, #{target['number']} is left alone: {reason}"
            return plan
        names |= set(changed_images(gh, target))
    sha = valid(publish.SHA_RE, images.git(staging_root, "rev-parse", "HEAD").strip(), "staging commit")
    files = read_files(staging_root)
    errors = []
    items, changed, _, _ = plan_items(files, data, state, Sources(state, offline=True), digest_of, errors.append,
                                      mailcow_tags(refs_at(gh, NIGHTLY, warn)), only=names)
    for text in errors:
        warn(text)
    if errors:
        plan["reason"] = f"#{number} waits, the updates for staging failed"
        return plan
    for repo, change in moved.items():
        if change["from"] and change["to"]:
            state["left"][repo] = dict(change, pull=number)
    plan.update(action="move", pull=number, pull_head=pull["head"]["sha"], staging=sha,
                target=target["number"] if target else None, items=items, body=staging_body(items), files=[])
    branch = branch_state(gh, sha, STAGING_BRANCH) if changed else None
    wanted = {path: blob_sha(text) for path, text in changed.items()}
    plan["branch_head"] = branch["head"] if branch else None
    if changed and (not branch or not branch["based"] or branch["files"] != wanted):
        plan.update(message=commit_message(items, STAGING_TITLE),
                    files=[{"path": path, "mode": file_mode(staging_root, path), "content": text}
                           for path, text in sorted(changed.items())])
    if changed:
        plan["reason"] = f"#{number} moves to staging with {len(items)} updates"
    else:
        plan["reason"] = f"staging takes none of the updates of #{number}, it gets closed"
    return plan


def collect(root, data, probes, gh, now, digest_of=images.registry_digest, warn=print, staging_root=None):
    """Returns the plan for apply. Updates data["state"]. staging_root is a checkout of staging."""
    head = images.git(root, "rev-parse", "HEAD").strip()
    if head != data["master"]:
        raise Error(f"the checkout is at {head[:12]}, the check ran at {data['master'][:12]}")
    state = data["state"]
    files = read_files(root)
    tags = images.compose_images(files[images.COMPOSE])
    for kind in ("scans", "probes", "probe_errors", "dropped"):
        for name in [name for name in state[kind] if name not in tags]:
            del state[kind][name]
    for name in data["probe"]:
        info = data["images"][name]
        result = probes.get(name)
        if result:
            state["probes"][name] = {
                "time": now, "published": info["digest"], "bases": info["bases"],
                "published_fixable": sorted(published_fixable(state, name, info["digest"])),
                "version": result["version"], "fixable": result["fixable"],
            }
            state["probe_errors"].pop(name, None)
        else:
            state["probe_errors"][name] = {"time": now, "published": info["digest"]}
    for name in [name for name, entry in state["dropped"].items() if entry["until"] <= now]:
        del state["dropped"][name]

    pull = current_pull(gh)
    reason = frozen(gh, pull) if pull else None
    if pull and not reason and publish.STAGING_LABEL in labels_of(pull):
        return move_plan(staging_root, data, state, gh, pull, digest_of, warn)
    ci_failed = False
    if pull and not reason:
        dropped, ci_failed = drop_failed(gh, pull, state, now)
        for name in dropped:
            warn(f"{name} is left out for a day, its CI build failed")
        if ci_failed:
            warn(f"the last CI run of #{pull['number']} failed outside the image builds")
    with open(os.path.join(staging_root, images.COMPOSE), encoding="utf-8") as f:
        carried = [(publish.compose_refs(f.read()), "staging has")]
    used = [refs_at(gh, NIGHTLY, warn)]
    target = current_pull(gh, STAGING_BRANCH, STAGING)
    if target:
        target_head = valid(publish.SHA_RE, target["head"]["sha"], "head commit")
        refs = refs_at(gh, target_head, warn)
        if bot_commit(gh, STAGING_BRANCH, target_head):
            carried.append((refs, f"#{int(target['number'])} has"))
        else:
            used.append(refs)
    reserved = mailcow_tags(*(refs for refs, _ in carried), *used)
    for number, refs in sorted(left_refs(gh, state, publish.compose_refs(files[images.COMPOSE])).items()):
        carried.append((refs, f"#{number} with the label staging had"))
    items, changed, held, skipped = plan_items(files, data, state, Sources(state, offline=True), digest_of, warn,
                                               reserved, carried)
    body = render_body(items, held, ci_failed, skipped)
    plan = {"action": "none", "master": data["master"], "items": items, "title": TITLE, "body": body}
    if reason:
        plan["reason"] = f"#{pull['number']} is left alone: {reason}"
    elif not items:
        plan["reason"] = "nothing to update"
        if pull:
            plan.update(action="close", reason=f"nothing left to update, #{pull['number']} gets closed",
                        comment=close_comment(held, skipped), pull=pull["number"], pull_head=pull["head"]["sha"])
    else:
        branch = branch_state(gh, data["master"])
        wanted = {path: blob_sha(text) for path, text in changed.items()}
        plan["branch_head"] = branch["head"] if branch else None
        if not branch or not branch["based"] or branch["files"] != wanted:
            plan.update(action="write", reason=f"{BRANCH} gets {len(items)} updates", message=commit_message(items),
                        files=[{"path": path, "mode": file_mode(root, path), "content": text}
                               for path, text in sorted(changed.items())])
        elif not pull:
            plan.update(action="open", reason=f"{BRANCH} is up to date, the pull request is missing")
        elif normalized(pull.get("body")) != normalized(body) or pull.get("title") != TITLE:
            plan.update(action="body", reason=f"#{pull['number']} gets a new description")
        else:
            plan["reason"] = f"#{pull['number']} is up to date"
    return plan


def message_of(data):
    return str((data or {}).get("message", ""))[:200]


def write_commit(gh, parent, files, message):
    entries = []
    for item in files:
        path = valid(PATH_RE, item.get("path"), "path")
        if item.get("mode") not in ("100644", "100755") or not isinstance(item.get("content"), str):
            raise Error(f"unexpected file entry for {path}")
        status, data, _ = gh.request("POST", "/git/blobs", {
            "content": base64.b64encode(item["content"].encode("utf-8")).decode(), "encoding": "base64"})
        if status != 201:
            raise Error(f"writing {path} failed: {message_of(data)}")
        entries.append({"path": path, "mode": item["mode"], "type": "blob",
                        "sha": valid(publish.SHA_RE, data.get("sha"), "blob")})
    tree = valid(publish.SHA_RE, gh.get(f"/git/commits/{parent}")["tree"]["sha"], "tree of the parent")
    status, data, _ = gh.request("POST", "/git/trees", {"base_tree": tree, "tree": entries})
    if status != 201:
        raise Error(f"writing the tree failed: {message_of(data)}")
    status, data, _ = gh.request("POST", "/git/commits", {"message": message, "tree": data["sha"], "parents": [parent]})
    if status != 201:
        raise Error(f"writing the commit failed: {message_of(data)}")
    return valid(publish.SHA_RE, data.get("sha"), "commit")


def branch_head(gh, branch):
    status, data, _ = gh.request("GET", f"/git/ref/heads/{branch}")
    return data["object"]["sha"] if status == 200 else None


def write_branch(gh, branch, parent, plan):
    """Writes the files of the plan as one commit on parent into branch. Returns (commit, None) or (None, why not)."""
    head = branch_head(gh, branch)
    if head != plan.get("branch_head"):
        return None, f"{branch} changed after the check, the next run takes care of it"
    if not isinstance(plan.get("files"), list) or not plan["files"] or not isinstance(plan.get("message"), str):
        raise Error("the plan has no files")
    commit = write_commit(gh, parent, plan["files"], plan["message"])
    if head:
        status, data, _ = gh.request("PATCH", f"/git/refs/heads/{branch}", {"sha": commit, "force": True})
        expected = 200
    else:
        status, data, _ = gh.request("POST", "/git/refs", {"ref": f"refs/heads/{branch}", "sha": commit})
        expected = 201
    if status != expected:
        raise Error(f"moving {branch} failed: {message_of(data)}")
    return commit, None


def pushed_head(gh, branch, plan):
    """The head of branch the plan saw, as long as the bot made the last push to it.

    Returns (head, None) or (None, why not).
    """
    head = plan.get("branch_head")
    if head is None or branch_head(gh, branch) != head or not bot_commit(gh, branch, head):
        return None, f"{branch} changed after the check, the next run takes care of it"
    return head, None


def open_pull(gh, title, branch, base, body, reviewers, head):
    """Opens the pull request and closes it again unless GitHub took head as its head commit."""
    status, data, _ = gh.request("POST", "/pulls", {"title": title, "head": branch, "base": base, "body": body})
    if status != 201:
        raise Error(f"opening the pull request failed: {message_of(data)}")
    number = int(data["number"])
    if (data.get("head") or {}).get("sha") != head:
        close_pull(gh, number, f"{branch} changed while the bot opened this pull request, it is closed.",
                   delete_branch=False)
        raise Error(f"#{number} got another head than {head[:12]}, it is closed")
    if reviewers:
        status, _, _ = gh.request("POST", f"/pulls/{number}/requested_reviewers", {"reviewers": list(reviewers)})
        if status != 201:
            print(f"warning: requesting reviews from {', '.join(reviewers)} failed", file=sys.stderr)
    return number


def update_pull(gh, number, title, body):
    status, data, _ = gh.request("PATCH", f"/pulls/{number}", {"title": title, "body": body})
    if status != 200:
        raise Error(f"updating #{number} failed: {message_of(data)}")


def close_pull(gh, number, comment, delete_branch=True):
    if not isinstance(comment, str) or not comment or len(comment) > 1000:
        raise Error("unexpected comment")
    status, data, _ = gh.request("PATCH", f"/pulls/{number}", {"state": "closed"})
    if status != 200:
        raise Error(f"closing #{number} failed: {message_of(data)}")
    status, _, _ = gh.request("POST", f"/issues/{number}/comments", {"body": comment})
    if status != 201:
        print(f"warning: the comment on #{number} failed", file=sys.stderr)
    if delete_branch:
        gh.request("DELETE", f"/git/refs/heads/{BRANCH}")


def move(gh, plan, pull, reviewers=()):
    """Writes the updates on top of staging, opens or updates its pull request and closes the one against master."""
    number = pull["number"]
    if plan.get("pull") != number or plan.get("pull_head") != pull["head"]["sha"] \
            or publish.STAGING_LABEL not in labels_of(pull):
        return f"#{number} changed after the check, the next run takes care of it"
    title, body = plan.get("title"), plan.get("body")
    if title != STAGING_TITLE or not isinstance(body, str) or len(body) > MAX_BODY:
        raise Error("unexpected title or description")
    if not isinstance(plan.get("items"), list) or not isinstance(plan.get("files"), list):
        raise Error("unexpected plan")
    moved_to = None
    if plan["items"]:
        target = current_pull(gh, STAGING_BRANCH, STAGING)
        if (target["number"] if target else None) != plan.get("target"):
            return f"the pull request against {STAGING} changed after the check, the next run takes care of it"
        reason = frozen(gh, target) if target else None
        if reason:
            return f"#{target['number']} is left alone: {reason}"
        if plan["files"]:
            head, why = write_branch(gh, STAGING_BRANCH, valid(publish.SHA_RE, plan.get("staging"), "staging commit"),
                                     plan)
        else:
            head, why = pushed_head(gh, STAGING_BRANCH, plan)
        if why:
            return why
        if target:
            moved_to = target["number"]
            update_pull(gh, moved_to, title, body)
        else:
            moved_to = open_pull(gh, title, STAGING_BRANCH, STAGING, body, reviewers, head)
    if moved_to:
        comment = f"Moved to staging: #{moved_to}, the updates come with the next release."
    else:
        comment = ("Staging has the updates of this pull request already, builds these images anew or uses other "
                   "versions, they come with the next release.")
    comment += (" The bot leaves these versions out for master until then. "
                "Remove the label `staging` here to get them back.")
    close_pull(gh, number, comment)
    return f"moved #{number} to #{moved_to}" if moved_to else f"closed #{number}"


def apply(gh, plan, reviewers=()):
    """Carries out the plan of collect. Checks again that nobody approved or held the pull request meanwhile."""
    action = plan.get("action")
    if action not in ("write", "open", "body", "close", "move"):
        return "nothing to do"
    master = valid(publish.SHA_RE, plan.get("master"), "master commit")
    if branch_head(gh, publish.BASE_BRANCH) != master:
        return f"{publish.BASE_BRANCH} moved after the check, the next run takes care of it"
    pull = current_pull(gh)
    reason = frozen(gh, pull) if pull else None
    if reason:
        return f"#{pull['number']} is left alone: {reason}"
    if action == "move":
        return move(gh, plan, pull, reviewers) if pull else "no pull request to move"
    if pull and publish.STAGING_LABEL in labels_of(pull):
        return f"#{pull['number']} got the label {publish.STAGING_LABEL}, the next run moves it"
    if action == "close":
        if not pull:
            return "no pull request to close"
        if plan.get("pull") != pull["number"] or plan.get("pull_head") != pull["head"]["sha"]:
            return f"#{pull['number']} changed after the check, the next run takes care of it"
        close_pull(gh, pull["number"], plan.get("comment"))
        return f"closed #{pull['number']}"
    title, body = plan.get("title"), plan.get("body")
    if title != TITLE or not isinstance(body, str) or len(body) > MAX_BODY:
        raise Error("unexpected title or description")
    if action == "write":
        head, why = write_branch(gh, BRANCH, master, plan)
    else:
        head, why = pushed_head(gh, BRANCH, plan)
    if why:
        return why
    if pull:
        if action != "write" and pull["head"]["sha"] != head:
            return f"#{pull['number']} changed after the check, the next run takes care of it"
        update_pull(gh, pull["number"], title, body)
        return f"updated #{pull['number']}"
    return f"opened #{open_pull(gh, title, BRANCH, publish.BASE_BRANCH, body, reviewers, head)}"


def reviewers_from(text):
    names = [name.strip() for name in (text or "").split(",") if name.strip()]
    good = [name for name in names if REVIEWER_RE.fullmatch(name)]
    if len(good) != len(names):
        print("warning: MAINT_REVIEWERS has entries that are no GitHub logins", file=sys.stderr)
    return good


def read_check(path, now):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("images"), dict) or not isinstance(data.get("probe"), list):
        raise Error(f"{path} is no result of check")
    result = {"master": valid(publish.SHA_RE, data.get("master"), "master commit"), "images": {},
              "state": clean_state(data.get("state"), now), "state_hash": str(data.get("state_hash", ""))}
    for name, info in data["images"].items():
        valid(images.NAME_RE, name, "image name")
        if not isinstance(info, dict) or not bases_ok(info.get("bases")):
            raise Error(f"unexpected entry for {name}")
        result["images"][name] = {"tag": valid(images.TAG_RE, info.get("tag"), f"tag of {name}"),
                                  "digest": valid(images.DIGEST_RE, info.get("digest"), f"digest of {name}"),
                                  "bases": info["bases"]}
    result["probe"] = [name for name in data["probe"] if name in result["images"]]
    return result


def read_probes(directory, names):
    """Results of the probe jobs. A missing or broken result counts as a failed test build."""
    found = {}
    for name in names:
        try:
            with open(os.path.join(directory, f"probe-{name}.json"), encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict) or data.get("name") != name:
                continue
            version = data.get("version")
            if version is not None:
                valid(images.VERSION_RE, version, f"version of {name}")
            found[name] = {"version": version, "fixable": findings(data.get("fixable"))}
        except (OSError, ValueError, Error, images.Error):
            continue
    return found


def write_json(path, data):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, sort_keys=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("check")
    p.add_argument("--state", required=True, help="saved state, missing or broken means a fresh start")
    p.add_argument("--output", required=True)
    p = sub.add_parser("probe")
    p.add_argument("--name", required=True)
    p.add_argument("--output", required=True)
    p = sub.add_parser("collect")
    p.add_argument("--check", required=True, help="output of check")
    p.add_argument("--probes", required=True, help="directory with the outputs of probe")
    p.add_argument("--staging", required=True, help="checkout of staging")
    p.add_argument("--state", required=True, help="where to write the new state")
    p.add_argument("--plan", required=True)
    p = sub.add_parser("apply")
    p.add_argument("--plan", required=True)
    p.add_argument("--digest", required=True, help="digest of the plan that collect put out")
    args = parser.parse_args(argv)
    root = os.getcwd()
    now = int(time.time())

    def warn(text):
        print(f"warning: {text}", file=sys.stderr)
        publish.summary(f"Warning: {text}")

    def github():
        return publish.GitHub(os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GH_TOKEN"),
                              bot=os.environ.get("MAINT_BOT_LOGIN"))

    try:
        if args.command == "check":
            state = load_state(args.state, now)
            before = state_hash(state)
            result = check(root, state, github(), now, warn=warn)
            result.update(state=state, state_hash=before)
            write_json(args.output, result)
            publish.write_outputs({"master": result["master"], "probe": json.dumps(result["probe"]),
                                   "count": str(len(result["probe"]))})
            publish.summary(f"Test builds: {', '.join(result['probe']) or 'none'}")
        elif args.command == "probe":
            result = probe(root, args.name)
            write_json(args.output, result)
            publish.summary(f"{args.name}: version {result['version'] or '-'}, {len(result['fixable'])} fixable findings")
        elif args.command == "collect":
            data = read_check(args.check, now)
            try:
                plan = collect(root, data, read_probes(args.probes, data["probe"]), github(), now, warn=warn,
                               staging_root=args.staging)
            finally:
                write_json(args.state, data["state"])
                same = state_hash(data["state"]) == data["state_hash"]
                publish.write_outputs({"state": "same" if same else "changed"})
            write_json(args.plan, plan)
            with open(args.plan, "rb") as f:
                digest = "sha256:" + hashlib.sha256(f.read()).hexdigest()
            publish.write_outputs({"action": plan["action"], "digest": digest})
            publish.summary(f"{plan['action']}: {plan['reason']}\n\n{plan['body'] if plan['items'] else ''}")
        elif args.command == "apply":
            plan = images.read_sealed(args.plan, args.digest)
            if not isinstance(plan, dict) or plan.get("master") != images.git(root, "rev-parse", "HEAD").strip():
                raise Error("the plan was not made for the checkout of this run")
            publish.summary(apply(github(), plan, reviewers_from(os.environ.get("REVIEWERS"))))
    except (Error, images.Error, publish.Error, OSError, ValueError, KeyError, TypeError,
            subprocess.TimeoutExpired) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
