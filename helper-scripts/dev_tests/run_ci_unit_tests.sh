#!/bin/bash
# Runs the unit tests of the CI helpers (tests/ci) in a throwaway container.
# Usage: helper-scripts/dev_tests/run_ci_unit_tests.sh [unittest arguments, e.g. test_images.TagTest]

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

if [ $# -eq 0 ]; then
  set -- discover -v
fi

docker run --rm -v "${REPO_DIR}:/app:ro" -w /app/tests/ci -e PYTHONDONTWRITEBYTECODE=1 python:3.12-alpine \
  sh -c 'apk add --no-cache --quiet git > /dev/null && exec python3 -m unittest "$@"' sh "$@"
