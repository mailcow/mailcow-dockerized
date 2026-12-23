#!/bin/bash
# Runs helper-scripts/ci/stack_test.sh in a throwaway Docker daemon (docker:dind), separate from any mailcow on this host.
# Needs about 6 GB of disk space for the images inside that daemon.
# Usage: helper-scripts/dev_tests/run_stack_test.sh [--keep] [--load IMAGE]...
#   --keep        keep the container for debugging (docker exec -it mailcow-stack-test sh), remove it with docker rm -f -v
#   --load IMAGE  copy a local image into the daemon, tag it with its name from docker-compose.yml first

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
NAME="mailcow-stack-test"
KEEP=n
LOAD=()

while [ $# -gt 0 ]; do
  case "$1" in
    --keep) KEEP=y; shift ;;
    --load) LOAD+=("$2"); shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if docker container inspect "${NAME}" > /dev/null 2>&1; then
  echo "Container ${NAME} exists, remove it first: docker rm -f -v ${NAME}" >&2
  exit 1
fi

cleanup() {
  if [ "${KEEP}" != "y" ]; then
    docker rm -f -v "${NAME}" > /dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

docker run -d --privileged --name "${NAME}" docker:dind > /dev/null
until docker exec "${NAME}" docker info > /dev/null 2>&1; do sleep 2; done
docker exec "${NAME}" apk add --no-cache --quiet bash curl jq openssl coreutils grep sed git > /dev/null

for image in "${LOAD[@]}"; do
  docker save "${image}" | docker exec -i "${NAME}" docker load
done

# Tracked and new files of the working tree, no ignored files (runtime data of a local instance)
git -C "${REPO_DIR}" ls-files -z --cached --others --exclude-standard \
  | tar -C "${REPO_DIR}" --null --ignore-failed-read -T - -cf - \
  | docker exec -i "${NAME}" sh -c 'mkdir -p /mailcow && tar -C /mailcow -xf -'

if ! docker exec "${NAME}" sh -c 'cd /mailcow && helper-scripts/ci/stack_test.sh start && helper-scripts/ci/stack_test.sh check'; then
  docker exec "${NAME}" sh -c 'cd /mailcow && helper-scripts/ci/stack_test.sh logs' | tail -n 400
  exit 1
fi
