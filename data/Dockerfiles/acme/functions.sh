#!/bin/bash

log_f() {
  if [[ ${2} == "no_nl" ]]; then
    echo -n "$(date) - ${1}"
  elif [[ ${2} == "no_date" ]]; then
    echo "${1}"
  elif [[ ${2} != "redis_only" ]]; then
    echo "$(date) - ${1}"
  fi
  ${REDIS_CMDLINE} LPUSH ACME_LOG "{\"time\":\"$(date +%s)\",\"message\":\"$(printf '%s' "${MAILCOW_HOSTNAME} - ${1}" | \
    tr '%&;$"[]{}-\r\n' ' ')\"}" > /dev/null
}

verify_email(){
  regex="^(([A-Za-z0-9]+((\.|\-|\_|\+)?[A-Za-z0-9]?)*[A-Za-z0-9]+)|[A-Za-z0-9]+)@(([A-Za-z0-9]+)+((\.|\-|\_)?([A-Za-z0-9]+)+)*)+\.([A-Za-z]{2,})+$"
  if [[ $1 =~ ${regex} ]]; then
    return 0
  else
    return 1
  fi
}

verify_hash_match(){
  CERT_HASH=$(openssl x509 -in "${1}" -noout -pubkey | openssl md5)
  KEY_HASH=$(openssl pkey -in "${2}" -pubout | openssl md5)
  if [[ ${CERT_HASH} != ${KEY_HASH} ]]; then
    log_f "Certificate and key hashes do not match!"
    return 1
  else
    log_f "Verified hashes."
    return 0
  fi
}

get_ipv4(){
  local IPV4=
  local IPV4_SRCS=
  local TRY=
  IPV4_SRCS[0]="ip4.mailcow.email"
  IPV4_SRCS[1]="ip4.nevondo.com"
  until [[ ! -z ${IPV4} ]] || [[ ${TRY} -ge 10 ]]; do
    IPV4=$(curl --connect-timeout 3 -m 10 -L4s ${IPV4_SRCS[$RANDOM % ${#IPV4_SRCS[@]} ]} | grep -E "^((25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)\.){3}(25[0-5]|2[0-4][0-9]|[01]?[0-9][0-9]?)$")
    [[ ! -z ${TRY} ]] && sleep 1
    TRY=$((TRY+1))
  done
  echo ${IPV4}
}

get_ipv6(){
  local IPV6=
  local IPV6_SRCS=
  local TRY=
  IPV6_SRCS[0]="ip6.mailcow.email"
  IPV6_SRCS[1]="ip6.nevondo.com"
  until [[ ! -z ${IPV6} ]] || [[ ${TRY} -ge 10 ]]; do
    IPV6=$(curl --connect-timeout 3 -m 10 -L6s ${IPV6_SRCS[$RANDOM % ${#IPV6_SRCS[@]} ]} | grep "^\([0-9a-fA-F]\{0,4\}:\)\{1,7\}[0-9a-fA-F]\{0,4\}$")
    [[ ! -z ${TRY} ]] && sleep 1
    TRY=$((TRY+1))
  done
  echo ${IPV6}
}

check_domain(){
    DOMAIN=$1
    # Collect all addresses (skip CNAME targets), prefer the one matching this server, else keep the last one
    A_DOMAIN=$(dig A ${DOMAIN} +short | grep -E "^([0-9]{1,3}\.){3}[0-9]{1,3}$")
    AAAA_DOMAIN=$(dig AAAA ${DOMAIN} +short | grep "^\([0-9a-fA-F]\{0,4\}:\)\{1,7\}[0-9a-fA-F]\{0,4\}$")
    A_DOMAIN=$(echo "${A_DOMAIN}" | grep -Fx "${IPV4:-ERR}" || echo "${A_DOMAIN}" | tail -n 1)
    AAAA_DOMAIN=$(for IP in ${AAAA_DOMAIN}; do expand ${IP}; done | grep -Fx "$(expand ${IPV6:-"0000:0000:0000:0000:0000:0000:0000:0000"})" || echo "${AAAA_DOMAIN}" | tail -n 1)
    # Hard-fail on CAA errors for MAILCOW_HOSTNAME
    PARENT_DOMAIN=$(echo ${DOMAIN} | cut -d. -f2-)
    CAAS=( $(dig CAA ${PARENT_DOMAIN} +short | sed -n 's/\d issue "\(.*\)"/\1/p') )
    if [[ ! -z ${CAAS} ]] && ! is_custom_acme_server; then
      if [[ ${CAAS[@]} =~ "letsencrypt.org" ]]; then
        log_f "Validated CAA for parent domain ${PARENT_DOMAIN}"
      else
        log_f "Lets Encrypt disallowed for ${PARENT_DOMAIN} by CAA record"
        return 1
      fi
    fi

    if [[ ${ACME_DNS_CHALLENGE} == "y" ]]; then
      log_f "ACME_DNS_CHALLENGE=y - skipping IP and HTTP validation for ${DOMAIN}"
      return 0
    fi
    if [[ ! -z ${AAAA_DOMAIN} ]]; then
      log_f "Found AAAA record for ${DOMAIN}: ${AAAA_DOMAIN} - skipping A record check"
      if [[ $(expand ${IPV6:-"0000:0000:0000:0000:0000:0000:0000:0000"}) == $(expand ${AAAA_DOMAIN}) ]] || [[ ${SKIP_IP_CHECK} == "y" ]] || [[ ${SNAT6_TO_SOURCE} != "n" ]]; then
        if verify_challenge_path "${DOMAIN}" 6; then
          log_f "Confirmed AAAA record with IP $(expand ${AAAA_DOMAIN})"
          return 0
        else
          log_f "Confirmed AAAA record with IP $(expand ${AAAA_DOMAIN}), but HTTP validation failed (${VERIFY_ERROR})"
        fi
      else
        log_f "Cannot match your IP $(expand ${IPV6:-"0000:0000:0000:0000:0000:0000:0000:0000"}) against hostname ${DOMAIN} (DNS returned $(expand ${AAAA_DOMAIN}))"
      fi
    elif [[ ! -z ${A_DOMAIN} ]]; then
      log_f "Found A record for ${DOMAIN}: ${A_DOMAIN}"
      if [[ ${IPV4:-ERR} == ${A_DOMAIN} ]] || [[ ${SKIP_IP_CHECK} == "y" ]] || [[ ${SNAT_TO_SOURCE} != "n" ]]; then
        if verify_challenge_path "${DOMAIN}" 4; then
          log_f "Confirmed A record ${A_DOMAIN}"
          return 0
        else
          log_f "Confirmed A record with IP ${A_DOMAIN}, but HTTP validation failed (${VERIFY_ERROR})"
        fi
      else
        log_f "Cannot match your IP ${IPV4} against hostname ${DOMAIN} (DNS returned ${A_DOMAIN})"
      fi
    else
      log_f "No A or AAAA record found for hostname ${DOMAIN}"
    fi
    return 1
}

verify_challenge_path(){
  if [[ ${SKIP_HTTP_VERIFICATION} == "y" ]]; then
    echo '(skipping check, returning 0)'
    return 0
  fi
  # verify_challenge_path URL 4|6, sets VERIFY_ERROR on failure
  local RESPONSE CURL_RC
  RANDOM_N=${RANDOM}${RANDOM}${RANDOM}
  echo ${RANDOM_N} > /var/www/acme/${RANDOM_N}
  RESPONSE=$(curl --insecure -${2} -L --max-time 30 --silent --write-out '\n%{http_code}' http://${1}/.well-known/acme-challenge/${RANDOM_N})
  CURL_RC=$?
  rm /var/www/acme/${RANDOM_N}
  if [[ ${CURL_RC} -ne 0 ]]; then
    case ${CURL_RC} in
      1) VERIFY_ERROR="redirect to an address without https" ;;
      6) VERIFY_ERROR="cannot resolve the name" ;;
      7) VERIFY_ERROR="cannot connect" ;;
      28) VERIFY_ERROR="timeout" ;;
      *) VERIFY_ERROR="curl error ${CURL_RC}" ;;
    esac
    return 1
  elif [[ ${RESPONSE##*$'\n'} != "200" ]]; then
    VERIFY_ERROR="HTTP status ${RESPONSE##*$'\n'}"
    return 1
  elif [[ "$(printf '%s' "${RESPONSE%$'\n'*}")" != "${RANDOM_N}" ]]; then
    VERIFY_ERROR="unexpected content"
    return 1
  fi
  return 0
}

# Check if a domain is covered by a wildcard (*.example.com) in ADDITIONAL_SAN
# Usage: is_covered_by_wildcard "subdomain.example.com"
# Returns: 0 if covered, 1 if not covered
# Note: Only returns 0 (covered) when DNS-01 challenge is enabled,
#       as wildcards cannot be validated with HTTP-01 challenge
is_covered_by_wildcard() {
  local DOMAIN=$1

  # Only skip if DNS challenge is enabled (wildcards require DNS-01)
  if [[ ${ACME_DNS_CHALLENGE} != "y" ]]; then
    return 1
  fi

  # Return early if no ADDITIONAL_SAN is set
  if [[ -z ${ADDITIONAL_SAN} ]]; then
    return 1
  fi

  # Extract parent domain (e.g., mail.example.com -> example.com)
  local PARENT_DOMAIN=$(echo ${DOMAIN} | cut -d. -f2-)

  # Check if ADDITIONAL_SAN contains a wildcard for this parent domain
  if [[ "${ADDITIONAL_SAN}" == *"*.${PARENT_DOMAIN}"* ]]; then
    return 0  # Covered by wildcard
  fi

  return 1  # Not covered
}

# Certificate with an EC key
is_ec_cert(){
  openssl x509 -in "${1}" -noout -text 2>/dev/null | grep -q 'id-ecPublicKey'
}

# Private key with an EC key
is_ec_key(){
  openssl pkey -in "${1}" -pubout -outform DER 2>/dev/null | openssl asn1parse -inform DER 2>/dev/null | grep -q 'id-ecPublicKey'
}

# Key type of the certificates: ACME_KEY_TYPE, otherwise the type of the current certificate, without one the type
# the ACME client used before ACME_KEY_TYPE existed (DNS-01 EC, HTTP-01 RSA)
acme_key_type(){
  case "${ACME_KEY_TYPE,,}" in
    rsa) echo rsa ;;
    ecdsa|ec) echo ecdsa ;;
    *)
      if [[ -s ${ACME_BASE}/cert.pem ]] && ! cmp -s ${ACME_BASE}/cert.pem /var/lib/ssl-example/cert.pem; then
        is_ec_cert ${ACME_BASE}/cert.pem && echo ecdsa || echo rsa
      elif [[ ${ACME_DNS_CHALLENGE} == "y" ]]; then
        echo ecdsa
      else
        echo rsa
      fi
      ;;
  esac
}

# Shared key of a type, every certificate folder starts with it
shared_key(){
  if [[ ${1} == "ecdsa" ]]; then
    echo ${ACME_BASE}/acme/ecdsa-key.pem
  else
    echo ${ACME_BASE}/acme/key.pem
  fi
}

# Keys of a certificate folder for both types; they are never replaced, so TLSA records stay valid when the type
# changes. The key of an existing certificate is kept, e.g. the EC key acme.sh created for DNS-01.
prepare_cert_keys(){
  local TYPE
  if [[ -s ${1}/key.pem ]]; then
    TYPE=rsa
    is_ec_key "${1}/key.pem" && TYPE=ecdsa
    [[ -s ${1}/${TYPE}-key.pem ]] || cp "${1}/key.pem" "${1}/${TYPE}-key.pem"
  fi
  for TYPE in rsa ecdsa; do
    [[ -s ${1}/${TYPE}-key.pem ]] || cp "$(shared_key ${TYPE})" "${1}/${TYPE}-key.pem"
    chmod 600 "${1}/${TYPE}-key.pem"
  done
}

# TLSA record (3 1 1) of a key
key_tlsa(){
  echo "3 1 1 $(openssl pkey -in "${1}" -pubout -outform DER 2>/dev/null | openssl dgst -sha256 -r | cut -d ' ' -f 1)"
}

# TLSA records of both keys of the server certificate for the DNS check; $1 = folder
set_tlsa_records(){
  local TYPE
  ${REDIS_CMDLINE} DEL ACME_TLSA > /dev/null
  for TYPE in rsa ecdsa; do
    [[ -s ${1}/${TYPE}-key.pem ]] && ${REDIS_CMDLINE} HSET ACME_TLSA ${TYPE} "$(key_tlsa "${1}/${TYPE}-key.pem")" > /dev/null
  done
  return 0
}

# Serial of the certificate a service presents; $1 = host:port, $2 = STARTTLS protocol
get_cert_serial(){
  echo | openssl s_client -connect ${1} -starttls ${2} 2>/dev/null | openssl x509 -inform pem -noout -serial 2>/dev/null | cut -d "=" -f 2
}

# A serial could be read; its length depends on the CA
valid_cert_serial(){
  [[ ${1} =~ ^[0-9A-Fa-f]+$ ]]
}

LE_DIRECTORY=https://acme-v02.api.letsencrypt.org/directory
LE_STAGING_DIRECTORY=https://acme-staging-v02.api.letsencrypt.org/directory

# Directory URL of the configured certificate authority
acme_server(){
  if [[ "${LE_STAGING}" =~ ^([yY][eE][sS]|[yY])+$ ]]; then
    echo ${LE_STAGING_DIRECTORY}
  elif [[ -n "${DIRECTORY_URL}" ]]; then
    echo "${DIRECTORY_URL}"
  else
    echo ${LE_DIRECTORY}
  fi
}

# An ACME service other than Let's Encrypt
is_custom_acme_server(){
  [[ "$(acme_server)" != "${LE_DIRECTORY}" && "$(acme_server)" != "${LE_STAGING_DIRECTORY}" ]]
}

# Unix time of the start or the end of a certificate; $1 = certificate, $2 = startdate or enddate
cert_date(){
  date -u -d "$(openssl x509 -in "${1}" -noout -${2} -dateopt iso_8601 | cut -d= -f2 | tr -d 'Z')" +%s
}

# Seconds before its end when a certificate is renewed: a third of its lifetime, at most 30 days
renew_before(){
  local BEFORE=$(( ($(cert_date "${1}" enddate) - $(cert_date "${1}" startdate)) / 3 ))
  [[ ${BEFORE} -gt 2592000 ]] && BEFORE=2592000
  echo ${BEFORE}
}

# Whether a certificate comes from the configured ACME service; $1 = folder
# Certificates from before this record count as from the configured service, they are replaced when due
from_acme_server(){
  [[ -f ${1}/acme-server ]] || acme_server > "${1}/acme-server"
  [[ "$(cat "${1}/acme-server")" == "$(acme_server)" ]]
}

# Issuer of a certificate in the format of RFC 2253, which does not change with the version of OpenSSL
cert_issuer(){
  openssl x509 -in "${1}" -noout -issuer -nameopt RFC2253
}

# Records the ACME service and the issuer of a new certificate; $1 = folder, $2 = certificate
remember_certificate(){
  acme_server > "${1}/acme-server"
  local ISSUER="$(cert_issuer "${2}")"
  touch ${ACME_BASE}/acme/issuers
  grep -qxF "${ISSUER}" ${ACME_BASE}/acme/issuers || echo "${ISSUER}" >> ${ACME_BASE}/acme/issuers
}

# Issuer of certificates that mailcow requested itself, others are left alone; $1 = output of cert_issuer
is_own_issuer(){
  [[ ${1} == *"Let's Encrypt"* || ${1} == *"mailcow"* || ${1} == *"Fake LE Intermediate"* ]] || grep -qxF "${1}" ${ACME_BASE}/acme/issuers 2>/dev/null
}

# Server certificate that mailcow requested before issuers were recorded: a copy of the certificate of one of its folders
issued_by_acme_client(){
  local DIR
  for DIR in ${ACME_BASE}/*/; do
    [[ -f ${DIR}domains ]] && cmp -s "${1}" "${DIR}cert.pem" && return 0
  done
  return 1
}

# CA certificate of an own ACME service (mailcow UI or /etc/acme/ca.pem), trusted next to the system CAs
install_acme_ca(){
  is_custom_acme_server || return 0
  local PEM="${ACME_CA_CERT}"
  if [[ -z "${PEM}" && -s /etc/acme/ca.pem ]]; then
    PEM="$(cat /etc/acme/ca.pem)"
  fi
  [[ -z "${PEM}" ]] && return 0
  { cat /etc/ssl/certs/ca-certificates.crt; echo; printf '%s\n' "${PEM}"; } > /tmp/acme-ca-bundle.pem
  export SSL_CERT_FILE=/tmp/acme-ca-bundle.pem CURL_CA_BUNDLE=/tmp/acme-ca-bundle.pem
  log_f "Trusting the CA certificate of the ACME service"
}

write_key(){
  local FILE=${1}; shift
  rm -f "${FILE}.tmp"
  (umask 077; "$@" > "${FILE}.tmp" 2> /dev/null) && [[ -s "${FILE}.tmp" ]] && mv -f "${FILE}.tmp" "${FILE}"
}

# acme.sh with the home of mailcow; it signs the CSRs of mailcow in csr/, as it ignores a CSR when the folder of the
# certificate holds a key, like the folders of DNS-01 certificates from before ACME_KEY_TYPE
acme_sh(){
  local WORK_HOME=${ACME_SH_CONFIG_HOME:-/var/lib/acme/acme-sh}
  mkdir -p "${WORK_HOME}/csr"
  "${ACME_SH_BIN:-/opt/acme.sh/acme.sh}" --home "${WORK_HOME}" --config-home "${WORK_HOME}" --cert-home "${WORK_HOME}/csr" "$@"
}

# $1 = output of acme.sh: the ACME service does not know the account any more (e.g. a CA that was reset), so the next
# acme_sh_register creates it again
acme_account_lost(){
  [[ "${1}" == *accountDoesNotExist* ]] || return 1
  log_f "The ACME service $(acme_server) does not know the account any more, registering it again"
  rm -f "$(acme_sh_marker)"
}

# Subject of a CSR for acme.sh, $1 = first name: without a common name acme.sh orders a single name twice.
# A common name holds at most 64 characters.
csr_subject(){
  if [[ ${#1} -le 64 ]]; then
    echo "/CN=${1}"
  else
    echo "/"
  fi
}

# The directory of an own ACME service answers; logs the error otherwise instead of the retries of acme.sh. Answers and
# errors of the service only go to the container log, the address is set in the mailcow UI.
check_acme_server(){
  local ERROR
  if ! ERROR=$(curl -sS --max-time 15 -o /dev/null "$(acme_server)" 2>&1); then
    log_f "Cannot reach the ACME service $(acme_server), the log of the acme container shows why"
    echo "${ERROR}"
    return 1
  fi
}

# Account of acme.sh at an own ACME service, with external account binding if set; registered once per service and key ID
acme_sh_marker(){
  echo ${ACME_SH_CONFIG_HOME:-/var/lib/acme/acme-sh}/registered-$(printf '%s %s' "$(acme_server)" "${ACME_EAB_KID}" | sha256sum | cut -c1-16)
}

acme_sh_register(){
  local MARKER=$(acme_sh_marker)
  [[ -f ${MARKER} ]] && return 0
  local ARGS=(--register-account --server "$(acme_server)")
  if [[ -n "${ACME_ACCOUNT_EMAIL}" && "${ACME_ACCOUNT_EMAIL}" != "me@example.com" ]]; then
    ARGS+=(-m "${ACME_ACCOUNT_EMAIL}")
  fi
  if [[ -n "${ACME_EAB_KID}" && -n "${ACME_EAB_HMAC_KEY}" ]]; then
    ARGS+=(--eab-kid "${ACME_EAB_KID}" --eab-hmac-key "${ACME_EAB_HMAC_KEY}")
  fi
  log_f "Registering the acme.sh account at $(acme_server)"
  local RESPONSE
  if ! RESPONSE=$(acme_sh "${ARGS[@]}" 2>&1); then
    log_f "Failed to register the acme.sh account, the log of the acme container shows why"
    echo "${RESPONSE}"
    return 1
  fi
  mkdir -p "$(dirname ${MARKER})"
  touch ${MARKER}
}

# Seconds until the first short-lived certificate in use is due for renewal, read by mailcow-pm (next_run_file in
# mailcow-pm.json). Certificates that are renewed 2 days or more before their end (a lifetime from 6 days) wait for the
# daily run.
write_next_run(){
  local NOW=$(date +%s) NEXT= NAME CERT BEFORE DUE
  for NAME in "${@}"; do
    CERT=${ACME_BASE}/${NAME}/cert.pem
    [[ -f ${CERT} ]] || continue
    BEFORE=$(renew_before "${CERT}")
    [[ ${BEFORE} -ge 172800 ]] && continue
    DUE=$(( $(cert_date "${CERT}" enddate) - BEFORE - NOW ))
    if [[ -z ${NEXT} || ${DUE} -lt ${NEXT} ]]; then
      NEXT=${DUE}
    fi
  done
  [[ -n ${NEXT} ]] && echo ${NEXT} > /tmp/acme-next-run
  return 0
}
