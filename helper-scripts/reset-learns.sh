#!/usr/bin/env bash
[[ -f mailcow.conf ]] && source mailcow.conf
[[ -f ../mailcow.conf ]] && source ../mailcow.conf

if [[ -z ${REDISPASS} ]]; then
  echo "Cannot find mailcow.conf, make sure this script is run from within the mailcow folder."
  exit 1
fi

read -r -p "Are you sure you want to reset learned hashes from Rspamd (fuzzy, bayes, neural)? [y/N] " response
response=${response,,}    # tolower
if [[ "$response" =~ ^(yes|y)$ ]]; then
  echo "Working, please wait..."
  # Redis outside of the stack (REDIS_HOST): the client of php-fpm-mailcow
  if [[ -n ${REDIS_HOST} ]]; then
    REDIS_ID=$(docker ps -qf name=php-fpm-mailcow)
    REDIS_ARGS="-h ${REDIS_HOST} -p ${REDIS_PORT:-6379}"
  else
    REDIS_ID=$(docker ps -qf name=redis-mailcow)
  fi
  RSPAMD_ID=$(docker ps -qf name=rspamd-mailcow)

  if [ -z ${REDIS_ID} ] || [ -z ${RSPAMD_ID} ]; then
    echo "Cannot determine Redis or Rspamd container ID"
    exit 1
  else
    echo "Stopping Rspamd container"
    docker stop ${RSPAMD_ID}
    echo "LUA will return nil when it succeeds or print a warning/error when it fails."
    for keys in 'RS*' 'BAYES*' 'learned*' 'fuzzy*' 'tRFANN*'; do
      echo "Deleting all ${keys} keys - if any"
      REDISCLI_AUTH="${REDISPASS}" docker exec -it -e REDISCLI_AUTH ${REDIS_ID} redis-cli ${REDIS_ARGS} EVAL "for _,k in ipairs(redis.call('keys', ARGV[1])) do redis.call('del', k) end" 0 "${keys}"
    done
    echo "Starting Rspamd container"
    docker start ${RSPAMD_ID}
  fi
fi
