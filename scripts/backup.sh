#!/usr/bin/env bash
# Back up all stored data into backups/<UTC timestamp>/ (run while the stack is up):
#   dlxr-postgres.dump             sessions, telemetry, RTT probes, video samples, SUS, chat, xAPI copies
#   learninglocker-mongo.archive.gz xAPI statements in the LRS
#   moodle-mariadb.sql.gz          Moodle database (users, courses, grades)
#   moodle-files.tar.gz            Moodle uploaded files (moodledata) and config.php
# Restore steps: README.md, section "Backup and restore".
. "$(dirname "$0")/lib.sh"
load_env

dest="$ROOT_DIR/backups/$(date -u +%Y%m%d-%H%M%S)"
mkdir -p "$dest"

info "PostgreSQL"
compose exec -T dlxr_db pg_dump -U "$DB_USER" -p "$DB_INTERNAL_PORT" -d "$DB_NAME" -Fc > "$dest/dlxr-postgres.dump"
info "Learning Locker MongoDB"
compose exec -T ll_mongo mongodump --quiet --port "$LL_MONGO_INTERNAL_PORT" --db "$LL_MONGO_DB" --archive --gzip > "$dest/learninglocker-mongo.archive.gz"
info "Moodle database"
compose exec -T -e MYSQL_PWD="$MOODLE_DB_ROOT_PASSWORD" moodle_mariadb \
    mysqldump -uroot -P "$MARIADB_INTERNAL_PORT" --single-transaction --routines "$MOODLE_DB_NAME" | gzip > "$dest/moodle-mariadb.sql.gz"
info "Moodle files"
compose exec -T moodle tar -C /bitnami -czf - moodledata moodle/config.php > "$dest/moodle-files.tar.gz"

info "backup written to ${dest#"$ROOT_DIR"/}"
ls -lh "$dest"
