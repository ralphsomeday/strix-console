#!/usr/bin/env bash
# Copy the keycloak, strix_web and strix_worker databases from the old Postgres
# to Railway's managed Postgres, then compare row counts.
#
# Usage: migrate_data.sh SOURCE_ADMIN_URL TARGET_ADMIN_URL
#   *_ADMIN_URL: superuser URLs ending in a database name (e.g. .../postgres).
# Run the bootstrap (python -m deploy.railway.bootstrap_db) against the
# target first, so the roles and empty databases exist. The source is only read.
# Use pg_dump/pg_restore of the server's major version, e.g. inside postgres:17.
set -euo pipefail

if [ "$#" -ne 2 ]; then
  sed -n '2,9p' "$0" >&2
  exit 2
fi
SOURCE=$1
TARGET=$2
DUMPS=$(mktemp -d)
trap 'rm -rf "$DUMPS"' EXIT

# Swap the database name at the end of an admin URL, keeping any ?query.
with_db() {
  printf '%s\n' "$1" | sed -E "s#^(postgres(ql)?://[^/]+)/[^?]*#\\1/$2#"
}
count() {
  psql "$(with_db "$1" "$2")" -tAX -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM $3"
}

for db in keycloak strix_web strix_worker; do
  target_rows=$(psql "$(with_db "$TARGET" "$db")" -tAX -v ON_ERROR_STOP=1 \
    -c "SELECT count(*) FROM pg_tables WHERE schemaname='public'")
  if [ "$target_rows" != "0" ]; then
    echo "Refusing: target database $db already has $target_rows tables. Nothing was changed." >&2
    exit 1
  fi
done

for db in keycloak strix_web strix_worker; do
  echo "Copying $db"
  pg_dump --format=custom --no-owner --no-privileges --file="$DUMPS/$db.dump" "$(with_db "$SOURCE" "$db")"
  pg_restore --no-owner --no-privileges --role="$db" --exit-on-error --single-transaction \
    --dbname="$(with_db "$TARGET" "$db")" "$DUMPS/$db.dump"
done

status=0
for check in "strix_worker jobs" "strix_worker job_archives" "keycloak user_entity"; do
  set -- $check
  before=$(count "$SOURCE" "$1" "$2")
  after=$(count "$TARGET" "$1" "$2")
  echo "$1.$2: source=$before target=$after"
  [ "$before" = "$after" ] || status=1
done
[ "$status" -eq 0 ] && echo "Row counts match." || echo "Row counts differ." >&2
exit "$status"
