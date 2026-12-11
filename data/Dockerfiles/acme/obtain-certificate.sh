#!/bin/bash

# Return values / exit codes
# 0 = cert created successfully
# 1 = cert renewed successfully
# 2 = cert not due for renewal
# * = errors


source /srv/functions.sh

CERT_DOMAINS=(${DOMAINS[@]})
CERT_DOMAIN=${CERT_DOMAINS[0]}
ACME_BASE=/var/lib/acme

TYPE=${1}
if [[ "${TYPE}" != "rsa" && "${TYPE}" != "ecdsa" ]]; then
  log_f "Unknown certificate type '${TYPE}' requested"
  exit 5
fi

if [[ "${ACME_DNS_CHALLENGE}" == "y" ]]; then
  exec /srv/obtain-certificate-dns.sh "$@"
fi
DOMAINS_FILE=${ACME_BASE}/${CERT_DOMAIN}/domains
CERT=${ACME_BASE}/${CERT_DOMAIN}/cert.pem
KEY=${ACME_BASE}/${CERT_DOMAIN}/key.pem
TYPE_KEY=${ACME_BASE}/${CERT_DOMAIN}/${TYPE}-key.pem
CSR=${ACME_BASE}/${CERT_DOMAIN}/acme.csr

if [[ -z ${CERT_DOMAINS[*]} ]]; then
  log_f "Missing CERT_DOMAINS to obtain a certificate"
  exit 3
fi

if [[ "${LE_STAGING}" =~ ^([yY][eE][sS]|[yY])+$ ]]; then
  if [[ ! -z "${DIRECTORY_URL}" ]]; then
    log_f "Cannot use DIRECTORY_URL with LE_STAGING=y - ignoring DIRECTORY_URL"
  fi
  log_f "Using Let's Encrypt staging servers"
  ACME_TINY_SERVER='--directory-url https://acme-staging-v02.api.letsencrypt.org/directory'
elif [[ ! -z "${DIRECTORY_URL}" ]]; then
  log_f "Using custom directory URL ${DIRECTORY_URL}"
  ACME_TINY_SERVER="--directory-url ${DIRECTORY_URL}"
fi

# the shared keys must already exist
mkdir -p ${ACME_BASE}/${CERT_DOMAIN}
prepare_cert_keys ${ACME_BASE}/${CERT_DOMAIN}

if [[ -f ${DOMAINS_FILE} && "$(cat ${DOMAINS_FILE})" ==  "${CERT_DOMAINS[*]}" ]]; then
  if [[ ! -f ${CERT} || ! -f "${KEY}" || -f "${ACME_BASE}/force_renew" ]]; then
    log_f "Certificate ${CERT} doesn't exist yet or forced renewal - start obtaining"
  elif ! cmp -s ${KEY} ${TYPE_KEY}; then
    log_f "Certificate ${CERT} does not use the ${TYPE} key - start obtaining"
  elif ! from_acme_server ${ACME_BASE}/${CERT_DOMAIN}; then
    log_f "Certificate ${CERT} comes from another ACME service - start obtaining"
  elif ! openssl x509 -checkend $(renew_before ${CERT}) -noout -in ${CERT} > /dev/null; then
    log_f "Certificate ${CERT} is due for renewal - start renewing"
  else
    log_f "Certificate ${CERT} validation done, neither changed nor due for renewal."
    exit 2
  fi
else
  log_f "Certificate ${CERT} missing or changed domains '${CERT_DOMAINS[*]}' - start obtaining"
fi


# Make backup
if [[ -f ${CERT} ]]; then
  DATE=$(date +%Y-%m-%d_%H_%M_%S)
  BACKUP_DIR=${ACME_BASE}/backups/${CERT_DOMAIN}/${DATE}
  log_f "Creating backups in ${BACKUP_DIR} ..."
  mkdir -p ${BACKUP_DIR}/
  [[ -f ${DOMAINS_FILE} ]] && cp ${DOMAINS_FILE} ${BACKUP_DIR}/
  [[ -f ${CERT} ]] && cp ${CERT} ${BACKUP_DIR}/
  [[ -f ${KEY} ]] && cp ${KEY} ${BACKUP_DIR}/
  [[ -f ${CSR} ]] && cp ${CSR} ${BACKUP_DIR}/
fi

# Generating CSR
CSR_SUBJECT="/"
is_custom_acme_server && CSR_SUBJECT=$(csr_subject "${CERT_DOMAIN}")
printf "[SAN]\nsubjectAltName=" > /tmp/_SAN
printf "DNS:%s," "${CERT_DOMAINS[@]}" >> /tmp/_SAN
sed -i '$s/,$//' /tmp/_SAN
openssl req -new -sha256 -key ${TYPE_KEY} -subj "${CSR_SUBJECT}" -reqexts SAN -config <(cat "$(openssl version -d | sed 's/.*"\(.*\)"/\1/g')/openssl.cnf" /tmp/_SAN) > ${CSR}

# acme-tiny writes info to stderr and ceritifcate to stdout
# The redirects will do the following:
# - redirect stdout to temp certificate file
# - redirect acme-tiny stderr to stdout (logs to variable ACME_RESPONSE)
# - tee stderr to get live output and log to dockerd

log_f "Checking resolver..."
until dig letsencrypt.org +time=3 +tries=1 @unbound > /dev/null; do
  sleep 2
done
log_f "Resolver OK"
if is_custom_acme_server; then
  # acme.sh signs the same CSR, it supports external account binding
  check_acme_server && acme_sh_register || exit 9
  mkdir -p /tmp/acme-webroot/.well-known
  ln -sfn /var/www/acme /tmp/acme-webroot/.well-known/acme-challenge
  log_f "Using acme.sh with $(acme_server)"
  for TRY in 1 2; do
    ACME_RESPONSE=$(acme_sh --server "$(acme_server)" --sign-csr --csr ${CSR} --webroot /tmp/acme-webroot \
      --fullchain-file /tmp/_cert.pem --force 2>&1 | tee /dev/fd/5; exit ${PIPESTATUS[0]})
    SUCCESS="$?"
    [[ ${SUCCESS} -ne 0 && ${TRY} -eq 1 ]] && acme_account_lost "${ACME_RESPONSE}" && acme_sh_register && continue
    break
  done
else
  log_f "Using command acme-tiny ${ACME_TINY_SERVER} --account-key ${ACME_BASE}/acme/account.pem --disable-check --csr ${CSR} --acme-dir /var/www/acme/"
  ACME_RESPONSE=$(acme-tiny ${ACME_TINY_SERVER} \
    --account-key ${ACME_BASE}/acme/account.pem \
    --disable-check \
    --csr ${CSR} \
    --acme-dir /var/www/acme/ 2>&1 > /tmp/_cert.pem | tee /dev/fd/5; exit ${PIPESTATUS[0]})
  SUCCESS="$?"
fi
ACME_RESPONSE_B64=$(echo "${ACME_RESPONSE}" | openssl enc -e -A -base64)
log_f "${ACME_RESPONSE_B64}" redis_only b64
case "$SUCCESS" in
  0) # cert requested
    log_f "Deploying certificate ${CERT}..."
    # Deploy the new certificate and key
    # Moving temp cert to {domain} folder
    if verify_hash_match /tmp/_cert.pem ${TYPE_KEY}; then
      RETURN=0  # certificate created
      if [[ -f ${CERT} ]]; then
        RETURN=1  # certificate renewed
      fi
      cp ${TYPE_KEY} ${KEY}
      chmod 600 ${KEY}
      mv -f /tmp/_cert.pem ${CERT}
      echo -n ${CERT_DOMAINS[*]} > ${DOMAINS_FILE}
      remember_certificate ${ACME_BASE}/${CERT_DOMAIN} ${CERT}
      rm /var/www/acme/* 2> /dev/null
      log_f "Certificate successfully obtained"
      exit ${RETURN}
    else
      log_f "Certificate was successfully requested, but key and certificate have non-matching hashes, ignoring certificate"
      exit 4
    fi
    ;;
  *) # non-zero is non-fun
    log_f "Failed to obtain certificate ${CERT} for domains '${CERT_DOMAINS[*]}'"
    redis-cli -h redis -a ${REDISPASS} --no-auth-warning SET ACME_FAIL_TIME "$(date +%s)"
    exit 100${SUCCESS}
    ;;
esac
