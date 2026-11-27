#!/bin/bash
# Access data of the DNS provider: /etc/acme/dns-01.conf, then the lines from the mailcow UI (ACME_DNS_CREDENTIALS)

SCRIPT_SOURCE="${BASH_SOURCE[0]:-${0}}"
if [[ "${SCRIPT_SOURCE}" == "${0}" ]]; then
  __dns_loader_standalone=1
else
  __dns_loader_standalone=0
fi

CONFIG_PATH="${ACME_DNS_CONFIG_FILE:-/etc/acme/dns-01.conf}"
# names the mailcow UI may not set, they change the container or the ACME client itself
DENIED_DNS_KEYS='^(PATH|HOME|SHELL|ENV|BASH_ENV|IFS|PS4|TZ|LD_.*|BASH.*|PYTHON.*|PERL.*|SSL_.*|CURL_.*|OPENSSL.*|ACME_.*|DB.*|REDIS.*|MAILCOW_.*|SKIP_.*|ENABLE_.*|LE_STAGING|DIRECTORY_URL|COMPOSE_.*|SNAT6?_TO_SOURCE|LOG_LINES|ADDITIONAL_SAN|AUTODISCOVER_SAN|ONLY_MAILCOW_HOSTNAME)$'

# Exports KEY=value lines from stdin; $1 = source for the log, $2 = y to refuse the names above
load_dns_lines(){
  local SOURCE="${1}" STRICT="${2}" LINE_NO=0 line line_trimmed KEY VALUE
  while IFS= read -r line || [[ -n "${line}" ]]; do
    LINE_NO=$((LINE_NO+1))
    line="${line%$'\r'}"
    line_trimmed="$(printf '%s' "${line}" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
    [[ -z "${line_trimmed}" ]] && continue
    [[ "${line_trimmed:0:1}" == "#" ]] && continue
    if [[ "${line_trimmed}" != *=* ]]; then
      log_f "Skipping invalid DNS config line ${LINE_NO} of ${SOURCE} (missing key=value)"
      continue
    fi
    KEY="${line_trimmed%%=*}"
    VALUE="${line_trimmed#*=}"
    KEY="$(printf '%s' "${KEY}" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
    VALUE="$(printf '%s' "${VALUE}" | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//')"
    if [[ ! "${KEY}" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || [[ "${STRICT}" == "y" && "${KEY^^}" =~ ${DENIED_DNS_KEYS} ]]; then
      log_f "Skipping DNS config line ${LINE_NO} of ${SOURCE} (key not allowed)"
      continue
    fi
    if [[ "${VALUE}" =~ ^\".*\"$ ]]; then
      VALUE="${VALUE:1:-1}"
    elif [[ "${VALUE}" =~ ^\'.*\'$ ]]; then
      VALUE="${VALUE:1:-1}"
    fi
    export "${KEY}"="${VALUE}"
    log_f "Exported DNS config key ${KEY} from ${SOURCE}"
  done
}

if [[ -f "${CONFIG_PATH}" || -n "${ACME_DNS_CREDENTIALS}" ]]; then
  source /srv/functions.sh
fi
if [[ -f "${CONFIG_PATH}" ]]; then
  log_f "Loading DNS-01 configuration from ${CONFIG_PATH}"
  load_dns_lines "${CONFIG_PATH}" n < "${CONFIG_PATH}"
fi
if [[ -n "${ACME_DNS_CREDENTIALS}" ]]; then
  log_f "Loading DNS-01 access data from the mailcow UI"
  load_dns_lines "the mailcow UI" y <<< "${ACME_DNS_CREDENTIALS}"
fi

if [[ $__dns_loader_standalone -eq 1 ]]; then
  exit 0
else
  return 0
fi
