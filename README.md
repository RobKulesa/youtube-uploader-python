# Volleyball Video Uploader

## Build and run flyway container:

```sh
docker build --target flyway --tag volleyball-flyway .
```

```sh
docker run -t --rm volleyball-flyway
```

## Build and push and run main container:

```sh
DOCKER_BUILDKIT=1 docker build --platform linux/amd64 --target runtime --tag robjkulesa/youtube-uploader-python .
```

```sh
docker image push robjkulesa/youtube-uploader-python
```

```sh
docker run -t --rm -v {path to videos}:/videos robjkulesa/youtube-uploader-python
```

## Releases

Enable **Allow GitHub Actions to create and approve pull requests** under Settings → Actions → General. Use Conventional Commits for commits and squash titles (`feat:`, `fix:`, `feat!:` for breaking changes). On main, [release-please](https://github.com/googleapis/release-please-action) opens or updates a release PR from the 0.1.0 baseline. Review CHANGELOG.md and check that pyproject.toml, uv.lock and the manifest agree before merging it. Merging the release PR creates a version tag and GitHub release. Docker publishing remains separate.

## Desktop sign-in

Create a Personal Mode project with YouTube Data API v3 enabled and download a Desktop OAuth client. Install Python 3.12 and uv on macOS, Windows or Linux. Pause uploader jobs. In the checkout run `uv run uploader auth --client-file "<private client JSON>" --token-file "<mounted private directory>/token.json" --channel-id "<channel ID from Studio>"`. Use your actual native paths. Complete consent in the browser on that computer. Never commit either file.

Mount the private directory read/write at /config in Docker and set YOUTUBE_CHANNEL_ID to the same ID. The default token path is /config/token.json. Use TOKEN_FILE to override. Keep the old credentials until validation passes. Repeat the desktop command to reconnect. Headless jobs never start consent. Exit 10 means sign in or check the mount, 11 indicates configuration and 12 indicates a temporary failure.

## Monthly authentication

Install deploy/unraid/auth-check.sh in Unraid User Scripts. Set UPLOADER_IMAGE to the versioned image and YOUTUBE_CHANNEL_ID in the script environment. Optionally override UPLOADER_CONFIG. Run it manually once with the uploader stopped, then schedule `0 9 1 * *` in server time. It runs `uploader auth-check --refresh` without media or database access, records last success in auth-health.json and alerts on failure. A revoked grant still requires desktop consent.

## Playlist synchronization

Preview with `uploader sync-playlist --directory "<event>" --playlist "<title>" --privacy unlisted --dry-run`. This command never sends media. Numeric file prefixes override game and playoff order. Use them for ambiguous rounds. Existing playlist titles and external clips are preserved. Use manual sorting on YouTube. Moves require --reorder. Code 2 indicates review is needed. --force is disabled. Media commands are preview-only pending the event migration.
