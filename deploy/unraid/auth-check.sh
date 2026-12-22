#!/bin/bash
# User Scripts custom schedule: 0 9 1 * *
set -eu
: "${UPLOADER_IMAGE:?Set a versioned image}" "${YOUTUBE_CHANNEL_ID:?Set channel ID}"
config=${UPLOADER_CONFIG:-/mnt/user/appdata/youtube-uploader-python/oauth}
exec 9>/var/lock/youtube-auth-check.lock
flock -n 9 || exit 0
rc=0
docker run --rm --mount "type=bind,src=$config,dst=/config" \
  -e "YOUTUBE_CHANNEL_ID=$YOUTUBE_CHANNEL_ID" "$UPLOADER_IMAGE" auth-check --refresh || rc=$?
case "$rc" in
  0) exit 0 ;;
  10) remedy="Check the token mount and run uploader auth on a desktop." ;;
  11) remedy="Check channel ID, client configuration and directory permissions." ;;
  12) remedy="Check connectivity and retry auth-check --refresh." ;;
  *) remedy="Check Docker and the uploader logs." ;;
esac
/usr/local/emhttp/webGui/scripts/notify -e "YouTube uploader" -s "Authorization check failed" -d "$remedy" -i alert || true
exit "$rc"
