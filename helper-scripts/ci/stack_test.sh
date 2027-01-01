#!/bin/bash
# Starts a complete mailcow from this checkout and checks web, API, mail flow, rspamd and SOGo.
# Runs on a fresh CI runner (.github/workflows/maintenance_ci.yml). Locally it belongs into a throwaway
# Docker daemon, see helper-scripts/dev_tests/run_stack_test.sh, never next to a running mailcow.
# Images that are not published yet have to be tagged locally with their name from docker-compose.yml.
# The stack runs without ClamAV (its signatures are a large download), "clamav IMAGE" checks a clamd image offline.
# Usage: helper-scripts/ci/stack_test.sh start|check|logs|stop|clamav IMAGE

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."

STATE="${STACK_TEST_STATE:-/tmp/mailcow-stack-test}"
MAIL_HOST="mail.mailcow.test"
DOMAIN="mailcow.test"
BASE="https://127.0.0.1"

fail() {
  echo "FAIL: $*" >&2
  exit 1
}

ok() {
  echo "ok: $*"
}

load_state() {
  [ -f "${STATE}/env" ] || fail "no stack test started, run start first"
  # shellcheck source=/dev/null
  source "${STATE}/env"
}

api() {
  local method="$1" path="$2"
  shift 2
  curl -sS -k --max-time 60 -X "${method}" -H "X-API-Key: ${API_KEY}" -H "Content-Type: application/json" "$@" "${BASE}${path}"
}

api_write() {
  local out
  out=$(api POST "$1" --data "$2")
  jq -e 'type == "array" and length > 0 and all(.[]; .type == "success")' <<< "${out}" > /dev/null \
    || fail "POST $1 answered: ${out}"
}

wait_for() {
  local what="$1" seconds="$2"
  shift 2
  local end=$((SECONDS + seconds))
  until "$@"; do
    [ "${SECONDS}" -lt "${end}" ] || fail "${what} not ready after ${seconds}s"
    sleep 5
  done
  ok "${what}"
}

api_ready() {
  [ "$(api GET /api/v1/get/status/containers -o /dev/null -w '%{http_code}' 2> /dev/null)" = "200" ]
}

curl_user() {
  local user="$1"
  shift
  curl -sS -k --max-time 60 -K "${STATE}/${user}.curlrc" "$@"
}

start() {
  [ ! -e mailcow.conf ] || fail "mailcow.conf exists, the stack test needs a fresh checkout"
  mkdir -p "${STATE}"
  (
    umask 077
    {
      echo "API_KEY=$(openssl rand -hex 24)"
      echo "PASS1=$(openssl rand -hex 12)Aa9-"
      echo "PASS2=$(openssl rand -hex 12)Aa9-"
      echo "TOKEN=$(openssl rand -hex 8)"
    } > "${STATE}/env"
  )
  load_state
  (
    umask 077
    for i in 1 2; do
      pass="PASS${i}"
      echo "user = \"user${i}@${DOMAIN}:${!pass}\"" > "${STATE}/user${i}.curlrc"
    done
  )

  MAILCOW_HOSTNAME="${MAIL_HOST}" MAILCOW_TZ=UTC SKIP_CLAMD=y ENABLE_IPV6=false ./generate_config.sh --dev < /dev/null
  local network
  network=$(sed -n 's/^IPV4_NETWORK=//p' mailcow.conf)
  sed -i \
    -e 's/^SKIP_LETS_ENCRYPT=.*/SKIP_LETS_ENCRYPT=y/' \
    -e "s/^#\?API_KEY=.*/API_KEY=${API_KEY}/" \
    -e "s/^#\?API_ALLOW_FROM=.*/API_ALLOW_FROM=127.0.0.1,${network}.1/" \
    mailcow.conf
  grep -q "^API_KEY=${API_KEY}$" mailcow.conf || fail "API_KEY not set in mailcow.conf"

  docker compose up -d --quiet-pull
  wait_for "API" 900 api_ready

  api_write /api/v1/add/domain "$(jq -n --arg d "${DOMAIN}" \
    '{domain: $d, description: "stack test", aliases: 10, mailboxes: 10, defquota: 512, maxquota: 1024, quota: 2048, active: 1, restart_sogo: 1}')"
  for i in 1 2; do
    pass="PASS${i}"
    api_write /api/v1/add/mailbox "$(jq -n --arg l "user${i}" --arg d "${DOMAIN}" --arg p "${!pass}" \
      '{local_part: $l, domain: $d, name: $l, password: $p, password2: $p, quota: 256, active: 1, force_pw_update: 0}')"
  done
  ok "domain ${DOMAIN} with user1 and user2"
}

check_containers() {
  local states bad
  states=$(docker compose ps --all --format json | jq -s 'if length > 0 and (.[0] | type) == "array" then .[0] else . end')
  [ "$(jq length <<< "${states}")" -gt 10 ] || fail "too few containers: ${states}"
  bad=$(jq -r '.[] | select(.State != "running" or .Health == "unhealthy") | "\(.Service) \(.State) \(.Health)"' <<< "${states}")
  [ -z "${bad}" ] || fail "containers not running: ${bad}"
  ok "$(jq length <<< "${states}") containers running"
}

check_web() {
  local page xml
  page=$(curl -sS -k --fail --max-time 60 "${BASE}/") || fail "UI does not answer"
  grep -qi "mailcow" <<< "${page}" || fail "UI answered without mailcow"
  ok "UI"
  xml=$(curl -sS -k --fail --max-time 60 "${BASE}/mail/config-v1.1.xml?emailaddress=user1@${DOMAIN}")
  grep -q "<incomingServer" <<< "${xml}" || fail "autoconfig answered: ${xml}"
  ok "autoconfig"
}

check_api() {
  local out
  out=$(api GET "/api/v1/get/mailbox/user1@${DOMAIN}")
  [ "$(jq -r '.username // empty' <<< "${out}")" = "user1@${DOMAIN}" ] || fail "API mailbox answered: ${out}"
  ok "API"
}

send_mails() {
  printf 'From: user1@%s\r\nTo: user2@%s\r\nSubject: %s-submission\r\n\r\nstack test\r\n' \
    "${DOMAIN}" "${DOMAIN}" "${TOKEN}" > "${STATE}/submission.eml"
  curl_user user1 --ssl-reqd "smtp://127.0.0.1:587" --mail-from "user1@${DOMAIN}" \
    --mail-rcpt "user2@${DOMAIN}" --upload-file "${STATE}/submission.eml" || fail "submission on port 587"
  ok "submission on port 587"

  printf 'From: ci@example.org\r\nTo: user2@%s\r\nSubject: %s-inbound\r\n\r\nstack test\r\n' \
    "${DOMAIN}" "${TOKEN}" > "${STATE}/inbound.eml"
  curl -sS --max-time 60 "smtp://127.0.0.1:25" --mail-from "ci@example.org" \
    --mail-rcpt "user2@${DOMAIN}" --upload-file "${STATE}/inbound.eml" || fail "delivery on port 25"
  ok "delivery on port 25"
}

imap_uid() {
  curl_user user2 "imaps://127.0.0.1/INBOX" -X "UID SEARCH HEADER Subject $1" | sed -n 's/^\* SEARCH \([0-9]*\).*/\1/p'
}

mail_arrived() {
  [ -n "$(imap_uid "$1")" ]
}

check_mailbox() {
  wait_for "IMAP: mail from port 587 in the inbox" 120 mail_arrived "${TOKEN}-submission"
  wait_for "IMAP: mail from port 25 in the inbox" 120 mail_arrived "${TOKEN}-inbound"
  local uid header list greeting
  uid=$(imap_uid "${TOKEN}-inbound")
  header=$(curl_user user2 "imaps://127.0.0.1/INBOX;UID=${uid};SECTION=HEADER") || fail "IMAP fetch"
  grep -qi "^X-Rspamd-Queue-Id:" <<< "${header}" || fail "mail from port 25 has no rspamd header: ${header}"
  ok "rspamd scanned the mail from port 25"
  list=$(curl_user user2 "pop3s://127.0.0.1/") || fail "POP3 login"
  grep -q "^[0-9]" <<< "${list}" || fail "POP3 lists no mail"
  ok "POP3"
  greeting=$(timeout 20 bash -c 'exec 3<> /dev/tcp/127.0.0.1/4190; while IFS= read -r line <&3; do echo "${line}"; [[ ${line} == OK* ]] && break; done') || true
  grep -q "IMPLEMENTATION" <<< "${greeting}" || fail "ManageSieve answered: ${greeting}"
  ok "ManageSieve"
}

check_rspamd() {
  local out
  out=$(printf 'From: ci@example.org\r\nTo: user2@%s\r\nSubject: test\r\n\r\nXJS*C4JDBQADN1.NSBN3*2IDNEN*GTUBE-STANDARD-ANTI-UBE-TEST-EMAIL*C.34X\r\n' "${DOMAIN}" \
    | docker compose exec -T rspamd-mailcow rspamc --ip 192.0.2.10 --from ci@example.org --rcpt "user2@${DOMAIN}")
  grep -q "^Action: reject" <<< "${out}" || fail "rspamd did not reject GTUBE: ${out}"
  ok "rspamd rejects GTUBE"
}

# The web login of SOGo goes through the mailcow UI, CalDAV checks nginx, the login check of mailcow and SOGo.
sogo_calendar() {
  local out
  out=$(curl_user user1 -X PROPFIND -H "Depth: 1" "${BASE}/SOGo/dav/user1@${DOMAIN}/Calendar/" 2> /dev/null) || return 1
  grep -q "/SOGo/dav/user1@${DOMAIN}/Calendar/personal" <<< "${out}"
}

check() {
  load_state
  check_containers
  check_web
  check_api
  send_mails
  check_mailbox
  check_rspamd
  wait_for "SOGo calendar over CalDAV" 180 sogo_calendar
  docker compose images
  echo "stack test passed"
}

# clamscan with a signature for a harmless test string, no network and no signature download
clamav() {
  local image="$1" out
  [[ "${image}" =~ ^[a-z0-9][a-z0-9./_:@-]*$ ]] || fail "invalid image: ${image}"
  out=$(docker run --rm --network none --entrypoint sh "${image}" -c '
    printf "mailcow-ci-scan-test\n" > /tmp/sample.txt
    printf "Mailcow.CI.Test:0:*:%s\n" "$(printf mailcow-ci-scan-test | od -An -tx1 | tr -d " \n")" > /tmp/ci.ndb
    clamscan --no-summary -d /tmp/ci.ndb /tmp/sample.txt' 2>&1) || true
  grep -q "Mailcow.CI.Test.UNOFFICIAL FOUND" <<< "${out}" || fail "clamscan in ${image} answered: ${out}"
  ok "clamscan in ${image}"
}

logs() {
  docker compose ps --all || true
  docker compose logs --no-color --timestamps --tail 300 || true
}

stop() {
  docker compose down -v --remove-orphans
}

case "${1:-}" in
  start) start ;;
  check) check ;;
  logs) logs ;;
  stop) stop ;;
  clamav) clamav "${2:-}" ;;
  *) echo "Usage: $0 start|check|logs|stop|clamav IMAGE" >&2; exit 2 ;;
esac
