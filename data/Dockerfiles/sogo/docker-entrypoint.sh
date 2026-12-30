#!/bin/bash

export REDIS_PORT=${REDIS_PORT:-6379}

echo "$TZ" > /etc/timezone

# Run hooks
for file in /hooks/*; do
  if [ -x "${file}" ]; then
    echo "Running hook ${file}"
    "${file}"
  fi
done

exec "$@"
