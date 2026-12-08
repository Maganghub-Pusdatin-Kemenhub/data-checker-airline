#!/bin/sh
(
set -eu

sql_escape() {
  printf '%s' "$1" | sed 's/\\/\\\\/g; s/'\''/'\'''\''/g'
}

ident_escape() {
  printf '%s' "$1" | sed 's/`/``/g'
}

require_var() {
  var_name="$1"
  eval "var_val=\${$var_name:-}"
  if [ -z "$var_val" ]; then
    echo "ERROR: $var_name must be set for INIT_ROLE=${INIT_ROLE:-unset}" >&2
    exit 1
  fi
}

run_sql() {
  MYSQL_PWD="${MYSQL_ROOT_PASSWORD}" mysql \
    --protocol=socket \
    -uroot \
    -hlocalhost \
    ${SOCKET:+--socket="$SOCKET"} \
    --default-character-set=utf8mb4
}

case "${INIT_ROLE:-}" in
  db1)
    require_var MYSQL_DATABASE
    require_var SOURCE_DB_USER
    require_var SOURCE_DB_PASSWORD

    db_id="$(ident_escape "$MYSQL_DATABASE")"
    ingest_user="$(sql_escape "$SOURCE_DB_USER")"
    ingest_pass="$(sql_escape "$SOURCE_DB_PASSWORD")"

    sql="
CREATE USER IF NOT EXISTS '${ingest_user}'@'%' IDENTIFIED BY '${ingest_pass}';
GRANT SELECT, INSERT, UPDATE, DELETE ON \`${db_id}\`.* TO '${ingest_user}'@'%';
"

    sql="${sql}
FLUSH PRIVILEGES;
"
    printf '%s\n' "$sql" | run_sql
    ;;

  db2)
    require_var MYSQL_DATABASE
    require_var DASHBOARD_DB_USER
    require_var DASHBOARD_DB_PASSWORD
    require_var DASHBOARD_DB_WRITER_USER
    require_var DASHBOARD_DB_WRITER_PASSWORD

    db_id="$(ident_escape "$MYSQL_DATABASE")"
    reader_user="$(sql_escape "$DASHBOARD_DB_USER")"
    reader_pass="$(sql_escape "$DASHBOARD_DB_PASSWORD")"
    writer_user="$(sql_escape "$DASHBOARD_DB_WRITER_USER")"
    writer_pass="$(sql_escape "$DASHBOARD_DB_WRITER_PASSWORD")"

    sql="
CREATE USER IF NOT EXISTS '${reader_user}'@'%' IDENTIFIED BY '${reader_pass}';
GRANT SELECT ON \`${db_id}\`.* TO '${reader_user}'@'%';
CREATE USER IF NOT EXISTS '${writer_user}'@'%' IDENTIFIED BY '${writer_pass}';
GRANT SELECT, INSERT, UPDATE, DELETE ON \`${db_id}\`.* TO '${writer_user}'@'%';
"

    if [ -n "${DASHBOARD_DB_CONTROL_USER:-}" ] && [ -n "${DASHBOARD_DB_CONTROL_PASSWORD:-}" ]; then
      ctrl_user="$(sql_escape "$DASHBOARD_DB_CONTROL_USER")"
      ctrl_pass="$(sql_escape "$DASHBOARD_DB_CONTROL_PASSWORD")"
      sql="${sql}
CREATE USER IF NOT EXISTS '${ctrl_user}'@'%' IDENTIFIED BY '${ctrl_pass}';
GRANT SELECT, INSERT ON \`${db_id}\`.runs TO '${ctrl_user}'@'%';
"
    fi

    sql="${sql}
FLUSH PRIVILEGES;
"
    printf '%s\n' "$sql" | run_sql
    ;;

  *)
    echo "ERROR: unknown INIT_ROLE='${INIT_ROLE:-}'" >&2
    exit 1
    ;;
esac
)
