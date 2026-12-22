#!/bin/bash
# Install disabled. Enable only after a private restart test.
set -eu
: "${UPLOADER_IMAGE:?}" "${YOUTUBE_CHANNEL_ID:?}" "${PGHOST:?}" "${PGDATABASE:?}" "${PGUSER:?}" "${DB_PASSWORD_FILE:?}"
config=${UPLOADER_CONFIG:-/mnt/user/appdata/youtube-uploader-python/oauth}
media=${MEDIA_ROOT:-/mnt/user/media/volleyball}
exec 9>/var/lock/youtube-discovery.lock
flock -n 9 || exit 0
exec docker run --rm \
  --mount "type=bind,src=$config,dst=/config" \
  --mount "type=bind,src=$media,dst=/videos,readonly" \
  --mount "type=bind,src=$DB_PASSWORD_FILE,dst=/run/secrets/db,readonly" \
  -e DB_PASSWORD_FILE=/run/secrets/db -e "PGHOST=$PGHOST" -e "PGPORT=${PGPORT:-5432}" \
  -e "PGDATABASE=$PGDATABASE" -e "PGUSER=$PGUSER" -e "YOUTUBE_CHANNEL_ID=$YOUTUBE_CHANNEL_ID" \
  "$UPLOADER_IMAGE" discover --privacy "${UPLOAD_PRIVACY:-private}" "$@"
