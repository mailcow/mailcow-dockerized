#!/usr/bin/env bash
# Run with bash on Linux. No Docker daemon or Mailcow installation required.
set -euo pipefail

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/helper-scripts" "$tmp/bin"
cp "$(dirname "$0")/../../helper-scripts/backup_and_restore.sh" "$tmp/helper-scripts/"
cd "$tmp"
printf 'COMPOSE_PROJECT_NAME=test\nREDISPASS=fixture\n' > mailcow.conf
ln -s mailcow.conf .env
echo 'image: mariadb:10.11' > docker-compose.yml

cat > bin/docker <<'DOCKER'
#!/usr/bin/env bash
set -eu
case $1 in
  image) echo 'backup@sha256:test' ;;
  manifest) echo '{"digest":"sha256:test"}' ;;
  volume) [[ $SCENARIO != missing-volume ]] ;;
  ps)
    [[ $* == *com.docker.compose.project=test* && $* == *com.docker.compose.service=redis-mailcow* ]]
    case $SCENARIO in
      stopped) exit 0 ;;
      multiple) printf 'first\nsecond\n' ;;
      *) echo redis ;;
    esac
    ;;
  exec)
    [[ $* == 'exec -e REDISCLI_AUTH redis redis-cli -e save' && $REDISCLI_AUTH == fixture ]]
    [[ $SCENARIO != save-failed ]]
    echo OK
    ;;
  run)
    [[ $* =~ /backup/(backup_[a-z]+\.tar\.zst) ]]
    file=${BASH_REMATCH[1]}
    dirs=("$MAILCOW_BACKUP_LOCATION"/mailcow-20*)
    case $SCENARIO in
      no-archive|no-sql-archive) exit 0 ;;
      tar-error) exit 2 ;;
      empty-archive) touch "${dirs[0]}/$file"; exit 1 ;;
    esac
    echo data > "${dirs[0]}/$file"
    if [[ $SCENARIO == live-changes ]]; then exit 1; fi
    ;;
  *) exit 2 ;;
esac
DOCKER
cat > bin/cp <<'COPY'
#!/usr/bin/env bash
if [[ $SCENARIO == copy-failed ]]; then exit 1; fi
exec /bin/cp "$@"
COPY
chmod +x bin/*
export PATH="$tmp/bin:$PATH"

check_backup() {
  export SCENARIO=$1 MAILCOW_BACKUP_LOCATION="$tmp/$1"
  local expected=$2 status=0 old="$MAILCOW_BACKUP_LOCATION/mailcow-old"
  shift 2
  mkdir -m 755 "$MAILCOW_BACKUP_LOCATION"
  mkdir "$old"
  touch -d '5 days ago' "$old"
  bash helper-scripts/backup_and_restore.sh backup "$@" > "$SCENARIO.log" 2>&1 || status=$?
  if [[ $status != "$expected" || ( $status == 0 && -d $old ) || ( $status != 0 && ! -d $old ) ]]; then
    echo "Unexpected exit status or retention for $SCENARIO (exit $status)" >&2
    cat "$SCENARIO.log" >&2
    exit 1
  fi
}

check_backup success 0 --delete-days 2 all
for component in vmail crypt redis rspamd postfix mariadb; do
  test -s "$MAILCOW_BACKUP_LOCATION"/mailcow-*/backup_"$component".tar.zst
done
check_backup live-changes 0 vmail --delete-days 2
for scenario in stopped multiple save-failed; do
  check_backup "$scenario" 1 redis crypt --delete-days 2
  test ! -e "$MAILCOW_BACKUP_LOCATION"/mailcow-20*/backup_redis.tar.zst
  test -s "$MAILCOW_BACKUP_LOCATION"/mailcow-20*/backup_crypt.tar.zst
done
for scenario in missing-volume copy-failed no-archive empty-archive tar-error; do
  check_backup "$scenario" 1 --delete-days 2 crypt
done
check_backup no-sql-archive 1 mysql --delete-days 2
check_backup typo 1 allx --delete-days 2
check_backup extra-argument 1 crypt unknown --delete-days 2
check_backup no-component 1 --delete-days 2
check_backup invalid-days 1 crypt --delete-days invalid
check_backup missing-days 1 crypt --delete-days
echo "Backup retention tests passed"
