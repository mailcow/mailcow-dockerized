#!/bin/bash
# Runs the unit tests of mailcow-pm (tests/pm) in a throwaway container with the Python packages the images use.
# Usage: helper-scripts/dev_tests/run_pm_unit_tests.sh [unittest arguments, e.g. test_supervisor]

set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
IMAGE="mailcow-pm-tests"

if [ $# -eq 0 ]; then
  set -- discover -v
fi

docker build --quiet -t "${IMAGE}" - > /dev/null <<'EOF'
FROM alpine:3.24
RUN apk add --no-cache python3 py3-jinja2 py3-pymysql
EOF

docker run --rm --network none \
  -v "${REPO_DIR}:/repo:ro" \
  -w /repo/tests/pm -e PYTHONPATH=/repo/data/Dockerfiles/pm -e PYTHONDONTWRITEBYTECODE=1 \
  --entrypoint python3 "${IMAGE}" -m unittest "$@"
