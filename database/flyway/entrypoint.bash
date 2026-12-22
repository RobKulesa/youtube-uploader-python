#!/usr/bin/env bash
set -eu
: "${FLYWAY_URL:?}" "${FLYWAY_USER:?}" "${FLYWAY_PASSWORD_FILE:?}"
FLYWAY_PASSWORD=$(cat "$FLYWAY_PASSWORD_FILE")
export FLYWAY_PASSWORD
exec /flyway/flyway -configFiles=/flyway/flyway.conf migrate
