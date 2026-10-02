#!/bin/bash
# Moodle container entrypoint.
#   1. the standard Bitnami setup (first start: installs Moodle)
#   2. pin-wwwroot.php (root) + configure.php (web server user):
#      DroneLabXR configuration, idempotent, every start
#   3. Apache + cron (Bitnami run.sh)
set -euo pipefail

. /opt/bitnami/scripts/moodle-env.sh
. /opt/bitnami/scripts/apache-env.sh
. /opt/bitnami/scripts/libbitnami.sh
. /opt/bitnami/scripts/liblog.sh
. /opt/bitnami/scripts/libos.sh
. /opt/bitnami/scripts/libwebserver.sh

print_welcome_page

info "** Starting Moodle setup **"
/opt/bitnami/scripts/"$(web_server_type)"/setup.sh
/opt/bitnami/scripts/php/setup.sh
/opt/bitnami/scripts/mysql-client/setup.sh
/opt/bitnami/scripts/postgresql-client/setup.sh
/opt/bitnami/scripts/moodle/setup.sh
/post-init.sh
info "** Moodle setup finished **"

info "** Applying DroneLabXR configuration **"
/opt/bitnami/php/bin/php /opt/dlxr/pin-wwwroot.php
run_as_user "$WEB_SERVER_DAEMON_USER" /opt/bitnami/php/bin/php /opt/dlxr/configure.php

exec /opt/bitnami/scripts/moodle/run.sh
