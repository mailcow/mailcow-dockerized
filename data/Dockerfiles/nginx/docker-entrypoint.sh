#!/bin/sh

PHPFPMHOST=${PHPFPMHOST:-"php-fpm-mailcow"}
SOGOHOST=${SOGOHOST:-"$IPV4_NETWORK.248"}
RSPAMDHOST=${RSPAMDHOST:-"rspamd-mailcow"}

# SOGo runs only with the sogo profile in COMPOSE_PROFILES
case ",$(printf '%s' "${COMPOSE_PROFILES-*}" | tr -d ' ')," in
  *,sogo,*|*,\*,*) SOGO_ENABLED=y ;;
  *) SOGO_ENABLED=n ;;
esac
export SOGO_ENABLED

until ping ${PHPFPMHOST} -c1 > /dev/null; do
  echo "Waiting for PHP..."
  sleep 1
done
if [ "${SOGO_ENABLED}" = "y" ]; then
  until ping ${SOGOHOST} -c1 > /dev/null; do
    echo "Waiting for SOGo..."
    sleep 1
  done
fi
if ! printf "%s\n" "${SKIP_RSPAMD}" | grep -E '^([yY][eE][sS]|[yY])+$' >/dev/null; then
  until ping ${RSPAMDHOST} -c1 > /dev/null; do
    echo "Waiting for Rspamd..."
    sleep 1
  done
fi

python3 /bootstrap.py

exec "$@"
