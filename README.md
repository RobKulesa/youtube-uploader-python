# Volleyball Video Uploader

## Build and verify

```sh
docker build --target flyway -t volleyball-flyway .
docker build --target runtime -t volleyball-uploader:local .
docker run --rm volleyball-uploader:local auth --help
```

Use the desktop sign-in and monthly check below before enabling uploads. See **PostgreSQL and permissions** for migration and runtime secrets. Always run migrations from the same revision as the uploader. The User Scripts in deploy/unraid are templates and have no schedule until installed.

## Releases

Enable **Allow GitHub Actions to create and approve pull requests** under Settings → Actions → General. Use Conventional Commits for commits and squash titles (`feat:`, `fix:`, `feat!:` for breaking changes). On main, [release-please](https://github.com/googleapis/release-please-action) opens or updates a release PR from the 0.1.0 baseline. Review CHANGELOG.md and check that pyproject.toml, uv.lock and the manifest agree before merging it. Merging the release PR creates a version tag and GitHub release. Docker publishing remains separate.

## Desktop sign-in

Create a Personal Mode project with YouTube Data API v3 enabled and download a Desktop OAuth client. Install Python 3.12 and uv on macOS, Windows or Linux. Pause uploader jobs. In the checkout run `uv run uploader auth --client-file "<private client JSON>" --token-file "<mounted private directory>/token.json" --channel-id "<channel ID from Studio>"`. Use your actual native paths. Complete consent in the browser on that computer. Never commit either file.

Mount the private directory read/write at /config in Docker and set YOUTUBE_CHANNEL_ID to the same ID. The default token path is /config/token.json. Use TOKEN_FILE to override. Keep the old credentials until validation passes. Repeat the desktop command to reconnect. Headless jobs never start consent. Exit 10 means sign in or check the mount, 11 indicates configuration and 12 indicates a temporary failure.

## Monthly authentication

Install deploy/unraid/auth-check.sh in Unraid User Scripts. Set UPLOADER_IMAGE to the versioned image and YOUTUBE_CHANNEL_ID in the script environment. Optionally override UPLOADER_CONFIG. Run it manually once with the uploader stopped, then schedule `0 9 1 * *` in server time. It runs `uploader auth-check --refresh` without media or database access, records last success in auth-health.json and alerts on failure. A revoked grant still requires desktop consent.

## Playlist synchronization

Preview with `uploader sync-playlist --directory "<event>" --playlist "<title>" --privacy unlisted --dry-run`. This command never sends media. Numeric file prefixes override game and playoff order. Use them for ambiguous rounds. Existing playlist titles and external clips are preserved. Use manual sorting on YouTube. Moves require --reorder. Code 2 indicates review is needed. --force is disabled. Apply the event migration before using media commands.

## PostgreSQL and permissions

Set PGHOST, PGPORT, PGDATABASE, PGUSER and DB_PASSWORD_FILE for media commands. Mount the password file read-only. Use a dedicated runtime role with schema usage, table SELECT/INSERT/UPDATE and sequence usage. Grant access to new tables after migration. The runtime defaults to UID/GID 10001. Give it write access to the private config directory and read-only access to media. Rotate previously embedded passwords and retire images with bundled secrets.

Run the Flyway target separately with FLYWAY_URL, FLYWAY_USER and FLYWAY_PASSWORD_FILE. The migrator needs DDL permissions and a readable secret mount. Check existing Flyway history before migrating. A fresh database needs a privileged bootstrap for the original V0.0 database setting. Integration tests use an isolated local PostgreSQL instance via `uv run --with pgserver==0.1.4 pytest`.

## Event migration and recovery

Stop old writers. Back up PostgreSQL and rehearse V0.3 on a copy. Check for duplicate remote playlist IDs before migrating. Legacy tables remain intact. Run `uploader migrate-history --dry-run` to list unmapped rows. For each historical folder, supply an owner-reviewed JSON mapping in intended order, e.g. `{"playlist_id":"PL...","privacy":"unlisted","files":{"Game 1.MOV":42}}` where 42 is the legacy upload row ID. Use `uploader migrate-history --directory "<event>" --mapping reviewed.json --dry-run` and repeat with --apply after verifying. Import requires a known video ID, channel ownership and verified membership. Reconcile unmatched history manually. Never mark the historical archive ready.

Preview new work using `uploader upload --directory "/videos/Event" --privacy unlisted --dry-run`. Omit --dry-run to run. Use a stable folder name per channel and verify ambiguous rounds before uploading. A legacy /videos single-folder mount needs a distinct --playlist for each event. Private is the default. Use --concurrent-uploads to tune the worker count.

Inspect `uploader reconcile --event ID` for recordings and uncertain operations. After checking YouTube Studio use --link-playlist ID or --recording ID --link-video ID to adopt confirmed results. Only when the write definitely did not take effect use --confirm-absent create, or --recording ID --confirm-absent upload|insert|move, before retrying. An ambiguous result must remain blocked. Stop scheduled jobs for recovery. Preserve the new ledger and reconcile remote writes before restoring a backup.

## Ready folders

Apply V0.4 and grant runtime access to discovery_scans. Mount the parent media directory read-only at /videos. When copying and naming is complete, create READY.txt inside each intended event. Create it again after changes. Preview with `uploader discover --dry-run`. The first live scan records the manifest, and a second unchanged scan processes it. Completed manifests are skipped. Remove the marker to exclude an event from future scans.

Set the database and auth variables in deploy/unraid/discover.sh's environment. DB_PASSWORD_FILE must point at the host secret. UPLOAD_PRIVACY defaults to private. Explicitly use unlisted for team links. Test with a dedicated private event and leave the User Script disabled until restart testing passes. Schedule every five minutes with `*/5 * * * *`.

## Resumable uploads

Apply V0.5 before starting workers. Keep the private config directory persistent. The uploader stores a protected session file there for each active recording. Do not delete those files on restart. Use UPLOAD_CHUNK_MIB (default 16) and --concurrent-uploads (default 2) to tune memory and network use. SIGTERM stops new transfers. Run the same command after interruption. An expired session that might have accepted the final chunk requires manual reconciliation.

The CLI prints progress, then checks processing and visibility. Rerun while processing is pending. Discovery rechecks pending events. A successful shareable event prints its playlist URL. Higher resolutions can still be processing. Private events stay private.
