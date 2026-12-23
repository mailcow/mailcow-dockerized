#!/bin/bash
# Writes a Trivy JSON report with the fixable HIGH and CRITICAL vulnerabilities of an image.
# Trivy runs as a container with a fixed version and reads a docker save archive, it gets no Docker socket.
# helper-scripts/ci/vulns.py compares two reports.
# Usage: helper-scripts/ci/trivy.sh IMAGE REPORT

set -euo pipefail

TRIVY_IMAGE="aquasec/trivy:0.77.0"
CACHE="${TRIVY_CACHE_DIR:-${HOME}/.cache/mailcow-trivy}"

image="${1:-}"
report="${2:-}"
if ! [[ "${image}" =~ ^[a-z0-9][a-z0-9./_:@-]*$ ]] || [ -z "${report}" ]; then
  echo "Usage: $0 IMAGE REPORT" >&2
  exit 2
fi

work=$(mktemp -d)
local_tag="mailcow-trivy-scan:$(basename "${work}")"
cleanup() {
  docker image rm "${local_tag}" > /dev/null 2>&1 || true
  rm -rf "${work}"
}
trap cleanup EXIT

if ! docker image inspect "${image}" > /dev/null 2>&1; then
  docker pull --quiet "${image}" > /dev/null
fi
docker tag "${image}" "${local_tag}"
docker save -o "${work}/image.tar" "${local_tag}"
mkdir -p "${CACHE}"
docker run --rm --user "$(id -u):$(id -g)" -v "${CACHE}:/cache" -v "${work}:/scan" "${TRIVY_IMAGE}" \
  image --cache-dir /cache --quiet --input /scan/image.tar --scanners vuln \
  --severity HIGH,CRITICAL --ignore-unfixed --format json --output /scan/report.json
cp "${work}/report.json" "${report}"
