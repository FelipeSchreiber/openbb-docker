# syntax=docker/dockerfile:1
#
# Build context must be the repository root, since dev_install.py installs
# packages from openbb_platform/ and cli/:
#   docker build -f /path/to/openbb-docker/Dockerfile -t openbb-platform .

FROM python:3.11-slim AS builder

ARG OPENBB_SOURCE_REVISION=97d575ea360144bafb71e986040f27f9df5d6cef

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential curl git \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

COPY . .

RUN test "$(git rev-parse HEAD)" = "${OPENBB_SOURCE_REVISION}" \
    && python openbb_platform/dev_install.py --routers

FROM python:3.11-slim

RUN useradd --create-home --shell /bin/bash openbb

COPY --from=builder /usr/local /usr/local
COPY --from=builder --chown=openbb:openbb /app /app

USER openbb
ENV HOME=/home/openbb
ENV PYTHONUNBUFFERED=1
ENV OPENBB_CONFIG=/app/openbb_platform/openbb.docker.toml

WORKDIR /app/openbb_platform

EXPOSE 6900 8001

CMD ["openbb-api"]
