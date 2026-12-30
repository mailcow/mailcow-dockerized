#!/usr/bin/env bash
[[ -f mailcow.conf ]] && source mailcow.conf
[[ -f ../mailcow.conf ]] && source ../mailcow.conf

if [[ -z ${DBUSER} ]] || [[ -z ${DBPASS} ]] || [[ -z ${DBNAME} ]]; then
	echo "Cannot find mailcow.conf, make sure this script is run from within the mailcow folder."
	exit 1
fi

SKIP_CONFIRM=false
if [[ "${1:-}" == "-y" || "${1:-}" == "--yes" ]]; then
    SKIP_CONFIRM=true
    shift # prevent $1 from bleeding into head -c${1:-16} below
fi

# MariaDB outside of the stack (DB_HOST): the client of php-fpm-mailcow
SQL_CONTAINER=mysql-mailcow
[[ -n ${DB_HOST} ]] && SQL_CONTAINER=php-fpm-mailcow

echo -n "Checking MySQL service... "
if [[ -z $(docker ps -qf name=${SQL_CONTAINER}) ]]; then
	echo "failed"
	echo "MySQL (${SQL_CONTAINER}) is not up and running, exiting..."
	exit 1
fi
SQL_CLIENT="docker exec -it $(docker ps -qf name=${SQL_CONTAINER}) mariadb"
[[ -n ${DB_HOST} ]] && SQL_CLIENT+=" --skip-ssl --host=${DB_HOST} --port=${DB_PORT:-3306}"

echo "OK"
if [[ "$SKIP_CONFIRM" == "true" ]]; then
    response="yes"
else
    read -r -p "Are you sure you want to reset the mailcow administrator account? [y/N] " response
    response=${response,,}
fi
if [[ "$response" =~ ^(yes|y)$ ]]; then
	echo -e "\nWorking, please wait..."
  random=$(</dev/urandom tr -dc _A-Z-a-z-0-9 2> /dev/null | head -c${1:-16})
  password=$(docker exec -it $(docker ps -qf name=dovecot-mailcow) doveadm pw -s SSHA256 -p ${random} | tr -d '\r')
	${SQL_CLIENT} -u${DBUSER} -p${DBPASS} ${DBNAME} -e "DELETE FROM admin WHERE username='admin';"
  ${SQL_CLIENT} -u${DBUSER} -p${DBPASS} ${DBNAME} -e "DELETE FROM domain_admins WHERE username='admin';"
	${SQL_CLIENT} -u${DBUSER} -p${DBPASS} ${DBNAME} -e "INSERT INTO admin (username, password, superadmin, active) VALUES ('admin', '${password}', 1, 1);"
	${SQL_CLIENT} -u${DBUSER} -p${DBPASS} ${DBNAME} -e "DELETE FROM tfa WHERE username='admin';"
	echo "
Reset credentials:
---
Username: admin
Password: ${random}
TFA: none
"
else
	echo "Operation canceled."
fi
