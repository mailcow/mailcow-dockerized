#!/usr/bin/env bash
# _modules/scripts/new_options.sh
# THIS SCRIPT IS DESIGNED TO BE RUNNING BY MAILCOW SCRIPTS ONLY!
# DO NOT, AGAIN, NOT TRY TO RUN THIS SCRIPT STANDALONE!!!!!!

# config_template for an existing installation: an option it does not have yet gets the value that mailcow used
# without it (the default of docker-compose.yml), even if new installations start with another one
update_template() {
  # keep the key type of the current certificate, without one the type the ACME client used so far
  local key_type=rsa
  if [[ -s data/assets/ssl/cert.pem ]] && ! cmp -s data/assets/ssl/cert.pem data/assets/ssl-example/cert.pem; then
    if openssl x509 -in data/assets/ssl/cert.pem -noout -text 2>/dev/null | grep -q 'id-ecPublicKey'; then
      key_type=ecdsa
    fi
  elif [[ "${ACME_DNS_CHALLENGE}" =~ ^([yY][eE][sS]|[yY])+$ ]]; then
    key_type=ecdsa
  fi

  config_template | sed -E \
    -e "s/^(ACME_KEY_TYPE)=.*/\1=${key_type}/" \
    -e 's/^(COMPOSE_PROJECT_NAME|MAILDIR_SUB)=.*/\1=/' \
    -e 's/^(HTTP_REDIRECT|USE_WATCHDOG)=.*/\1=n/' \
    -e 's/^(SKIP_FTS|WATCHDOG_NOTIFY_BAN)=.*/\1=y/'
}

# Adds an option to mailcow.conf where config_template has it: behind the option before it, with its comment
add_option() {
  local line name text="" at before=()

  while IFS= read -r line; do
    text+="${line}"$'\n'
    [[ "${line}" =~ ^#?([A-Za-z0-9_]+)= ]] || continue
    name="${BASH_REMATCH[1]}"
    [[ "${name}" == "$1" ]] && break
    before=("${name}" "${before[@]}")
    text=""
  done <<< "$(update_template)"

  # The closest option before it that mailcow.conf has
  for name in "${before[@]}"; do
    at=$(grep -n "^#\?${name}=" mailcow.conf | tail -n 1 | cut -d ':' -f 1)
    [[ -n "${at}" ]] && break
  done
  at="${at:-$(wc -l < mailcow.conf)}"

  echo "Adding new option \"$1\" to mailcow.conf"
  # A new block also needs an empty line below it
  [[ "${text}" == $'\n'* && -n "$(sed -n "$((at + 1))p" mailcow.conf)" ]] || text="${text%$'\n'}"
  sed -i --follow-symlinks "${at}r /dev/stdin" mailcow.conf <<< "${text}"
}

adapt_new_options() {
  local option

  sed -i --follow-symlinks '$a\' mailcow.conf
  for option in $(config_template | sed -nE 's/^#?([A-Za-z0-9_]+)=.*/\1/p'); do
    # Only generate_config.sh has a value for these
    [[ "${option}" =~ ^(MAILCOW_HOSTNAME|TZ|DBPASS|DBROOT)$ ]] && continue
    grep -q "^#\?${option}=" mailcow.conf || add_option "${option}"
  done
}
