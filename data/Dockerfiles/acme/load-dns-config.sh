#!/bin/bash
# Access data of the DNS provider: the lines from the mailcow UI (ACME_DNS_CREDENTIALS) or else /etc/acme/dns-01.conf.
# Never both: a value set in the UI must not decide where access data from the file are sent.

SCRIPT_SOURCE="${BASH_SOURCE[0]:-${0}}"
if [[ "${SCRIPT_SOURCE}" == "${0}" ]]; then
  __dns_loader_standalone=1
else
  __dns_loader_standalone=0
fi

CONFIG_PATH="${ACME_DNS_CONFIG_FILE:-/etc/acme/dns-01.conf}"

# Exports KEY=value lines from stdin and counts them in DNS_EXPORTED; $1 = source for the log, $2 = y to take only the fields
# /etc/acme/dns-apis.json lists for the chosen DNS API, with a value of their type
load_dns_lines(){
  local SOURCE="${1}" STRICT="${2}" LINE_NO=0 line line_trimmed KEY VALUE NAME TYPE
  local TEXT_VALUE='^([A-Za-z0-9_][A-Za-z0-9._~:+=@,-]*)?$'
  local -A FIELDS=()
  if [[ "${STRICT}" == "y" ]]; then
    while IFS='=' read -r NAME TYPE; do
      [[ -n "${NAME}" ]] && FIELDS["${NAME}"]="${TYPE}"
    done < <(jq -r --arg api "${ACME_DNS_PROVIDER}" '.dns_apis[$api].fields // {} | to_entries[] | "\(.key)=\(.value)"' /etc/acme/dns-apis.json 2> /dev/null)
  fi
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
    if [[ ! "${KEY}" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]]; then
      log_f "Skipping DNS config line ${LINE_NO} of ${SOURCE} (key not allowed)"
      continue
    fi
    if [[ "${STRICT}" == "y" && -z "${FIELDS[${KEY}]+set}" ]]; then
      log_f "Skipping DNS config line ${LINE_NO} of ${SOURCE} (${KEY} of ${ACME_DNS_PROVIDER} belongs in dns-01.conf)"
      continue
    fi
    if [[ "${VALUE}" =~ ^\".*\"$ ]]; then
      VALUE="${VALUE:1:-1}"
    elif [[ "${VALUE}" =~ ^\'.*\'$ ]]; then
      VALUE="${VALUE:1:-1}"
    fi
    if [[ "${STRICT}" == "y" && ( "${VALUE}" =~ [[:space:][:cntrl:]] || "${VALUE}" == *[\'\\]* ) ]]; then
      log_f "Skipping DNS config line ${LINE_NO} of ${SOURCE} (the value of ${KEY} holds a space, a single quote, a backslash or a control character)"
      continue
    fi
    if [[ "${STRICT}" == "y" && "${FIELDS[${KEY}]}" == "url" && -n "${VALUE}" && ( "${VALUE,,}" != https://?* || "${VALUE}" == *[\"\'\`\\\<\>]* ) ]]; then
      log_f "Skipping DNS config line ${LINE_NO} of ${SOURCE} (${KEY} takes an https address only)"
      continue
    fi
    if [[ "${STRICT}" == "y" && "${FIELDS[${KEY}]}" == "text" && ! "${VALUE}" =~ ${TEXT_VALUE} ]]; then
      log_f "Skipping DNS config line ${LINE_NO} of ${SOURCE} (${KEY} takes letters, digits and . _ ~ : + = @ , - only)"
      continue
    fi
    export "${KEY}"="${VALUE}"
    DNS_EXPORTED=$((DNS_EXPORTED+1))
    log_f "Exported DNS config key ${KEY} from ${SOURCE}"
  done
}

if [[ -f "${CONFIG_PATH}" || -n "${ACME_DNS_CREDENTIALS}" ]]; then
  source /srv/functions.sh
fi
DNS_EXPORTED=0
if [[ -n "${ACME_DNS_CREDENTIALS}" ]]; then
  log_f "Loading DNS-01 access data from the mailcow UI"
  load_dns_lines "the mailcow UI" y <<< "${ACME_DNS_CREDENTIALS}"
fi
# read by obtain-certificate-dns.sh
DNS_FROM_UI=${DNS_EXPORTED}
if [[ -f "${CONFIG_PATH}" && ${DNS_FROM_UI} -gt 0 ]]; then
  log_f "Not loading ${CONFIG_PATH}, the mailcow UI holds the access data"
elif [[ -f "${CONFIG_PATH}" ]]; then
  log_f "Loading DNS-01 configuration from ${CONFIG_PATH}"
  load_dns_lines "${CONFIG_PATH}" n < "${CONFIG_PATH}"
fi

if [[ $__dns_loader_standalone -eq 1 ]]; then
  exit 0
else
  return 0
fi
