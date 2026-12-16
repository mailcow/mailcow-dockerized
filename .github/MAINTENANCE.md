# Maintenance updates

Component and security updates can be released without waiting for the next staging release.
They go as short-lived pull requests directly against `master`. The CI builds and tests them,
a maintainer approves, and a workflow publishes the tested images. A maintainer then merges, creates the release
and opens the back-merge into `staging`. With the repository variable `MAINT_AUTO_MERGE` set to `true` the workflow
does these steps as well. A human always decides about the merge into `master`.

Features and larger changes still go through `staging`. Its images are built and published automatically
as well, see [Staging images](#staging-images).

## Sources of maintenance pull requests

| Branch | Opened by | Content |
|---|---|---|
| `maint/updates` | the update bot, every hour | patch versions of the components and of mariadb, redis, memcached and ofelia, new base images, fixable vulnerabilities |
| `maint/<topic>` | a maintainer | anything urgent, branched from `origin/master` |
| `maint/updates-staging` | the update bot, after the label `staging` | updates of the bot for the next release, against `staging` |

Renovate only works on `staging`: minor and major updates. Patch updates of the components come from the bot
and reach `staging` with the back-merge.

A maintenance pull request must not change `.github/`, `helper-scripts/ci/`, `helper-scripts/dev_tests/` or
`tests/ci/`, its branch needs these folders as they are on `master`. Such changes go through `staging`.

## Update bot

`maintenance_updates.yml` runs `helper-scripts/ci/updates.py` every hour (minute 17, or by hand). It looks for:

- patch versions within the current minor version: nginx (Docker Hub), ClamAV, SOGo together with SOPE,
  postfix-tlspol (GitHub tags), rspamd (package pool, amd64 and arm64), and the images of others in
  `docker-compose.yml` with the same suffix (`redis:7.4.12-alpine` -> `redis:7.4.13-alpine`)
- fixable HIGH and CRITICAL vulnerabilities of the published images (Trivy, scanned again with every new Trivy database)
- fresh builds: every image is built once a day (amd64, not pushed), at once when its base image or its published
  image changed or the published image has new findings. A fresh build that fixes findings or brings a newer version
  of its component gets a new tag, a fresh build with an older version is never proposed. This also catches packages
  without a pinned version, e.g. unbound from Alpine edge, postfix from Debian or PHP from its base image.

Everything goes into one commit on top of `master` in the branch `maint/updates` and one pull request. It lists
every image with its old and new tag and the reason, and the fixed findings. The bot rebuilds the commit when
`master` moves or something new comes up, and closes the pull request when nothing is left to update.
New tags skip tags that exist in ghcr.io or are used in `docker-compose.yml` of `staging`, `nightly` or the open
pull request `maint/updates-staging`.

Updates that `staging` (or the open pull request `maint/updates-staging`, while the bot made its last push) carries
already are left to the next release, the pull request lists them under "Left to staging":

- a new version: `staging` has the same version or a later patch of the same minor version
  (`nginx:1.30.9-1` covers nginx 1.30.9, a different minor version such as `1.31.0-1` does not)
- a fresh build of the same version: `staging` has a newer tag of the image, it builds the image anyway

Updates that fix CRITICAL findings always go to `master`.

The bot leaves the pull request alone while

- a maintainer approved its head commit (publishing runs)
- it carries the label `hold`, or it is a draft
- its last commit was pushed by somebody else (a fix by hand)

Set `hold` before pushing a fix by hand. After a fix by hand the bot only takes over again when the pull request
is closed, it then writes the branch anew within the hour.

The GitHub App of the bot only acts while `master` is still the commit the run started from, and opens or describes
a pull request only over the commit it pushed itself and the run saw. A pull request that GitHub opens over another
commit is closed again at once.

When the CI of an image fails (job `build <image> <arch>` or `image <image>`), the bot leaves the image out
for a day and builds it fresh again. Other failures (unit tests, stack test) need a person, the pull request
says so: re-run the failed jobs, or set `hold` and push a fix.

The bot keeps the answers of its sources and the results of scans and fresh builds in the Actions cache.
Without the cache it starts from scratch, that only costs time.

### Moving the updates to the next release (label `staging`)

When the updates can wait, set the label `staging` on the pull request of the bot (no approval needed). Within the
hour the bot works its updates out again against `staging`, writes them as one commit on top of `staging` into the
branch `maint/updates-staging`, opens or updates the pull request against `staging` and closes its pull request
against `master` with a link. A second move puts the updates of both into `maint/updates-staging`, written anew on
top of `staging`. Merge that pull request like any other into `staging`, `staging_images.yml` builds its images.

- Publish never takes a pull request with the label `staging`. `hold`, a draft or a fix by hand stop the move,
  on both pull requests.
- A fresh build of an image moves only while `staging` uses the tag of `master`, otherwise `staging` builds the image
  anyway. A new version moves only when `staging` uses the same minor version, otherwise the next release brings
  the version of `staging`.
- The bot leaves the versions of the closed pull request out for `master` until the next release (as long as `master`
  keeps the tags it had then), also those it could not move. A newer version comes to `master` again, as do updates
  that fix CRITICAL findings. Remove the label `staging` from the closed pull request to get its versions back.

## Image tags

Every change below `data/Dockerfiles/<image>/` (or in a shared build context such as `pm` that the Dockerfile uses)
needs a new tag of `ghcr.io/mailcow/<image>` in `docker-compose.yml`. A new tag without a change is a rebuild.
The new tag must not exist in ghcr.io yet. The build contexts are real folders of the checkout, no symlinks, and
`docker-compose.yml` names ghcr.io only in lines `image: ghcr.io/mailcow/<image>:<tag>` (no anchors, quotes or
digests). Manifest lists are read as strictly as Docker reads them: no keys that differ only in case.

- Images of a component (nginx, clamd, dovecot, phpfpm, postfix, postfix-tlspol, rspamd, sogo, unbound): `<version>-<revision>`.
  The version has to be the version of the component in the built image (SOGo: `SOGO_VERSION` in the Dockerfile).
  Same version: next revision (`1.30.7-1` -> `1.30.7-2`). New version: revision 1 (`1.30.8-1`).
- Own images (acme, dockerapi, netfilter, olefy, watchdog): `<major>.<minor>`, counted up by 0.01 (`1.99` -> `2.00`).

`python3 helper-scripts/ci/images.py next-tag --name <image> --tag <current> [--version <version>]` computes the next tag,
`set-tag` writes it into `docker-compose.yml`.

Tags that `master` uses are released and never change. `staging` gives a changed image a tag newer than the one of
`master` and may keep that tag while it changes the image further, see [Staging images](#staging-images).
A maintenance pull request needs a tag that does not exist in ghcr.io yet.
A conflict at an image tag in the back-merge means both sides changed the image: keep the change of `staging`
and give it a tag above both.

## CI (`maintenance_ci.yml`)

Runs for every push to a branch `maint/*` of this repository (not `maint/updates-staging`), with the workflow and
the helpers of the pushed commit:

1. Images to build (changes since the branch left `master`) and tag rules.
2. Build of every changed image for amd64 and arm64 on native runners, pushed to `ghcr.io/<owner>/ci`.
3. Manifest list (read back, it has to hold exactly both builds), version in the tag, ClamAV test scan (clamd),
   Trivy comparison with the published image (job summary).
4. Job `images`: the list of the built images in the artifact `images`.
5. Unit tests (CI helpers, PHP, netfilter).
6. Stack test: a complete mailcow with the new images, checks web, API, mail flow, rspamd, IMAP, POP3, ManageSieve and SOGo.

The job of the stack test is called `stack <digest>`, the digest is the sha256 of the list. Publish copies only a
list with this digest, uploaded before the job `images` ended, so later uploads to the run change nothing. Code of
the branch reaches the runner only from
step 5 on (the PHP tests can write to the checkout), up to step 4 it runs in builds and in containers without the
checkout. So publish only takes a list from the first attempt of a run: re-running the unit or stack tests is fine,
after re-running all jobs or a build push a new commit.

`helper-scripts/dev_tests/run_stack_test.sh` runs the stack test locally in a throwaway Docker daemon,
`helper-scripts/dev_tests/run_ci_unit_tests.sh` the unit tests of the CI helpers.

## Staging images

A tag in `docker-compose.yml` of `staging` that `master` does not use is open: it has to be newer than the tag of
`master` (`1.99` -> `2.00`, `1.30.7-1` -> `1.30.9-1`), and `staging` builds it again whenever the sources of the
image change, until a release brings it to `master`. The sources are the git trees of `data/Dockerfiles/<image>`
and of the shared build contexts the Dockerfile uses (`pm`). Their fingerprint is stored in the annotation
`org.mailcow.source` of the manifest list.

1. `staging_check.yml`, for every pull request against `staging`, also from forks: tag rules against `master` and a
   test build (amd64 and arm64, not pushed) with the version check of every image whose tag or sources the pull
   request changes. A tag that exists in ghcr.io but was not built by `staging` is reported here already.
2. `staging_images.yml`, after every push to `staging`: builds the open tags that are missing in ghcr.io or carry
   other sources, for amd64 and arm64 into `ghcr.io/<owner>/ci`, checks the versions (ClamAV test scan for clamd),
   tests the complete stack and lists the images in the artifact `images`. As in the CI of the maintenance
   branches the job `stack <digest>` seals the list, also an empty one. Rule errors stop the run.
   Started by hand with `refresh` it builds every open tag again, for example to pick up fresh packages.
3. `staging_publish.yml` runs from `master` afterwards (environment `release`) and copies these images by digest
   to `ghcr.io/mailcow/<image>:<tag>`, only from a run of `staging_images.yml` on the head of `staging` and only
   the sealed list of its first attempt. A run of an older commit publishes nothing, the run of the head does.
   It leaves out an image when `staging` moved on (other tag, other sources) or `master` uses the tag.

A tag that exists but was not built by `staging` (no annotation `org.mailcow.source`, e.g. from a maintenance update
or an old build by hand) stays untouched, `staging` needs another tag for it.

Before a release: start `staging_images.yml` with `refresh`, wait for `Staging publish`, then merge `staging` into
`master`. From then on `master` uses these tags and they stay as they are.

## Publish

`maintenance_publish.yml` runs from `master` when the CI or `maintenance_trigger.yml` (approval) finished,
and every hour (minute 47). It looks at all open maintenance pull requests and publishes the oldest one for which
all of these hold:

- the pull request is open, no draft, against `master`, from a branch `maint/*` of this repository, and it never had
  another base branch, also not after GitHub moved it because its base branch was deleted (approvals only count in
  a new pull request then)
- the last CI run for the push of the head commit to this branch succeeded, with the image list of its first attempt
- a maintainer (role admin or maintain) approved exactly the head commit. GitHub does not allow approving your own
  pull request, a pull request of a maintainer needs the approval of another one.
- no maintainer requested changes
- nothing below `.github/`, `helper-scripts/ci/`, `helper-scripts/dev_tests/` or `tests/ci/` changed, and these
  folders are the same as on `master`

Then it:

1. compares the images the pull request needs with the image list of the CI (checked against the digest)
2. checks the pull request again and copies these images by digest to `ghcr.io/mailcow/<image>:<tag>`
   (no second build)
3. checks the pull request once more and merges it (squash), then deletes its `maint/` branch
4. creates the next release (`2026-12` -> `2026-12a`, `2026-11b` -> `2026-11c`) on the merge commit in `master` with
   the old and new tag of every changed image
5. opens the pull request `master` -> `staging`. Merge it with a merge commit, `nightly` follows with the usual pull request from `staging`.

Steps 3 to 5 only run with the repository variable `MAINT_AUTO_MERGE` set to `true`. Without it publishing stops
after the copy and comments on the pull request that its images are published, with the next release name and text.
A maintainer then does steps 3 to 5 by hand: merge (squash) and delete the branch, create the release on the merge
commit, open the back-merge pull request. Merge only after this comment and only the commit it names: the new tags
exist only after the copy, the images of a later push were never copied.
Publish leaves a pull request with this comment of the GitHub App for its head commit alone.

A new push after the approval needs a new approval.

## When something fails

- Before the merge: fix the cause, the next run (at the latest the hourly one) tries again while the approval
  is valid. Images that were already copied are kept, a second run accepts the same digest.
  If the fix needs a new push, count these tags up once more, the copied tags stay unused (the bot does that by itself).
  A new push needs a new approval.
- After the merge: create the release or the back-merge pull request by hand.
- Publish runs wait for each other. GitHub keeps only the newest waiting run, that is enough because every run
  looks at all open maintenance pull requests.
- A closed `maint/updates` pull request comes back within the hour as long as there is something to update. Use `hold` instead.
