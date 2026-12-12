# OpenBB Platform Docker image

This repository contains a Dockerfile adapted from the build recipe for the
OpenBB Platform image published as `ghcr.io/felipeschreiber/openbb-platform`.
The build is tied to
the upstream source revision
[`97d575ea360144bafb71e986040f27f9df5d6cef`](https://github.com/openbq-org/OpenBB/commit/97d575ea360144bafb71e986040f27f9df5d6cef).

The Dockerfile builds from the upstream repository rather than bundling a
second copy of OpenBB's source code. The source revision is pinned, but the
installer resolves dependencies without enforcing the upstream lock file.
The base image and `uv` are also unpinned, so rebuilding can produce a
different image. Use the published image digest below for the exact image.

## Requirements

- Docker with BuildKit enabled
- Git
- A Linux/amd64 host (the published image is amd64)
- Several gigabytes of free disk space; the current image is about 6.9 GB

## Build

Run these commands from this repository's directory. They fetch only the
pinned upstream commit, then use this repository's Dockerfile and ignore file
with the upstream repository as the build context:

```bash
mkdir openbb-source
git -C openbb-source init
git -C openbb-source remote add origin https://github.com/openbq-org/OpenBB.git
git -C openbb-source fetch --depth 1 origin 97d575ea360144bafb71e986040f27f9df5d6cef
git -C openbb-source checkout --detach FETCH_HEAD

docker build --platform linux/amd64 \
  -f "$PWD/Dockerfile" \
  -t openbb-platform:97d575ea360 \
  openbb-source
```

The Dockerfile checks the source checkout revision before installing the
tracked OpenBB packages and routers.

## Run

The default command starts the OpenBB API on port 6900. Bind it to localhost:

```bash
cp .env.example .env
# Optionally edit .env to add credentials for the providers you use.
docker run --rm --name openbb-platform \
  --env-file .env \
  -p 127.0.0.1:6900:6900 \
  openbb-platform:97d575ea360
```

Open [http://localhost:6900/docs](http://localhost:6900/docs) for the API
documentation. Stop the container with `Ctrl+C`.

The template lists all credential fields reported by the providers in this
pinned image. They are optional unless required by the specific provider or
endpoint; Nasdaq, for example, does not require an API key. Other OpenBB
versions or extensions may support additional providers and keys. Credentials
are read from the environment at startup: restart the container after editing
`.env`. Keep the populated file private.

**Security:** this image starts the API with authentication disabled. Keep it
bound to localhost unless you have separately configured appropriate access
controls. Although port 8001 is exposed and configured in the image, the
default `openbb-api` command does not start the MCP server.

## Pull the published image

To download the already-built image instead of rebuilding it, use its immutable
digest:

```bash
docker pull ghcr.io/felipeschreiber/openbb-platform@sha256:aa0b6f4a0edae59106d4bfd721d79b2be0cfa7894c88d4321cc7b6a61744ea39
```

The Dockerfile and build-context ignore rules are derived from the upstream
OpenBB repository, licensed under Apache-2.0. See [NOTICE](NOTICE) and
[LICENSE](LICENSE).
