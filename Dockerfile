##############
### Flyway
##############

FROM flyway/flyway:10-alpine AS flyway

USER flyway
# Copy the flyway files to the container
COPY ./database/flyway /flyway
USER root
RUN chmod +x /flyway/entrypoint.bash
ENTRYPOINT ["/flyway/entrypoint.bash"]

USER root

RUN apk add --no-cache tzdata
ENV TZ=America/New_York
RUN apk add --no-cache postgresql-client bash
USER flyway

##############
### Builder
##############
FROM python:3.12-slim AS builder

USER root
WORKDIR /app

RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt -qq update && apt -qq -y --no-install-recommends install git

# Build uv app with dependencies installed
ENV UV_CACHE_DIR=/tmp/uv_cache

COPY pyproject.toml uv.lock README.md /app/
COPY src /app/src/

RUN pip install --upgrade pip && \
    pip install uv && \
    uv sync --frozen

RUN --mount=type=cache,target=$UV_CACHE_DIR \
    chown -R root:root /app && \
    uv build --sdist

##############
### Runtime
##############
FROM python:3.12-slim AS runtime

USER root

COPY --from=builder /app/dist/*.tar.gz .

ENV TOKEN_FILE=/config/token.json

RUN pip install *.tar.gz && rm *.tar.gz
USER 10001:10001

ENTRYPOINT ["uploader"]
