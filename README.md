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
