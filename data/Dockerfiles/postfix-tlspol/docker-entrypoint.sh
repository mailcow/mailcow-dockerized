#!/bin/bash

export REDIS_PORT=${REDIS_PORT:-6379}

exec "$@"