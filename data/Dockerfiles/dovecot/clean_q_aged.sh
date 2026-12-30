#!/bin/bash

source /source_env.sh

# MariaDB: the socket of mysql-mailcow, or DB_HOST outside of the stack
MYSQL_CONN="--socket=/var/run/mysqld/mysqld.sock"
[[ -n "${DB_HOST}" ]] && MYSQL_CONN="--host=${DB_HOST} --port=${DB_PORT}"

MAX_AGE=$(redis-cli --raw -h ${REDIS_HOST} -p ${REDIS_PORT:-6379} -a ${REDISPASS} --no-auth-warning GET Q_MAX_AGE)

if [[ -z ${MAX_AGE} ]]; then
  echo "Max age for quarantine items not defined"
  exit 1
fi

NUM_REGEXP='^[0-9]+$'
if ! [[ ${MAX_AGE} =~ ${NUM_REGEXP} ]] ; then
  echo "Max age for quarantine items invalid"
  exit 1
fi

TO_DELETE=$(mariadb --skip-ssl ${MYSQL_CONN} -u ${DBUSER} -p${DBPASS} ${DBNAME} -e "SELECT COUNT(id) FROM quarantine WHERE created < NOW() - INTERVAL ${MAX_AGE//[!0-9]/} DAY" -BN)
mariadb --skip-ssl ${MYSQL_CONN} -u ${DBUSER} -p${DBPASS} ${DBNAME} -e "DELETE FROM quarantine WHERE created < NOW() - INTERVAL ${MAX_AGE//[!0-9]/} DAY"
echo "Deleted ${TO_DELETE} items from quarantine table (max age is ${MAX_AGE//[!0-9]/} days)"
