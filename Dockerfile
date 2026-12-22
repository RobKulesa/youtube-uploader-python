FROM flyway/flyway:10-alpine AS flyway
USER root
RUN apk add --no-cache bash tzdata && adduser -D -u 10001 migrator
COPY ./database/flyway /flyway
RUN chmod +x /flyway/entrypoint.bash
ENV TZ=America/New_York
USER migrator
ENTRYPOINT ["/flyway/entrypoint.bash"]

FROM python:3.12-slim AS builder
WORKDIR /app
COPY pyproject.toml uv.lock README.md ./
COPY src ./src/
RUN pip install --no-cache-dir uv && uv sync --locked --no-dev --no-editable

FROM python:3.12-slim AS runtime
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
ENV TOKEN_FILE=/config/token.json PYTHONUNBUFFERED=1
USER 10001:10001
ENTRYPOINT ["/app/.venv/bin/uploader"]
