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


## Brazilian data service (IBGE, Banco Central, CVM, ANBIMA and Broadcast)

A companion FastAPI service is provided in `brazil-api/`. It is deliberately
separate from the pinned upstream OpenBB installation: this avoids modifying
upstream packages or claiming that the official OpenBB provider registry
contains connectors that are not present in the pinned revision.

Build and start the Brazilian service from this repository:

```bash
docker compose -f docker-compose.brazil.yml up --build -d
```

The service binds to `127.0.0.1:6901` and publishes its interactive API docs
at `http://127.0.0.1:6901/docs` and OpenAPI schema at
`http://127.0.0.1:6901/openapi.json`.

Initial endpoints:

| Source | Endpoint | Coverage |
| --- | --- | --- |
| IBGE | `GET /ibge/agregados` | Search/list aggregate tables |
| IBGE | `GET /ibge/indicadores/{indicator_id}` | Aggregate variable metadata |
| IBGE | `GET /ibge/series/{aggregate_id}/{variable_id}` | Time series by locality and period |
| BACEN | `GET /bacen/sgs/{series_code}` | SGS time series |
| BACEN | `GET /bacen/ptax` | PTAX daily currency quotation |
| CVM | `GET /cvm/funds/cadastro` | Public investment-fund registry |
| CVM | `GET /cvm/funds/information/{year}/{month}` | Monthly daily fund information |
| CVM | `GET /cvm/company/{DFP\|ITR}/{year}/{statement}` | Public company financial statements |
| ANBIMA | `GET /anbima/status` | Shows whether an entitled API is configured |
| ANBIMA | `GET /anbima/{resource_path}` | Pass-through to the configured, entitled ANBIMA API |

CVM ZIP endpoints accept a `limit` parameter (default 5,000 rows; maximum
50,000) and enforce `MAX_CSV_BYTES` (default 50 MiB). They fetch public
CVM-hosted datasets; data availability depends on the requested period and
statement code. IBGE and BACEN endpoints use their public upstream APIs.

ANBIMA is different: this repository does not assume a free, unrestricted
public API or redistribute licensed market data. Configure the base URL and
bearer token only if you have an ANBIMA API product/entitlement:

```bash
ANBIMA_API_BASE_URL=https://your-entitled-anbima-api.example
ANBIMA_API_TOKEN=your_token
```

The service is unauthenticated and should remain bound to localhost or behind
an authenticated gateway. The ANBIMA pass-through is intentionally limited to
a configured base URL and a relative resource path. Upstream terms, rate
limits, licensing and credentials remain applicable.

### Broadcast Datafeed: daily equity history

The companion exposes `GET /broadcast/status` and
`GET /broadcast/equity/price/historical`. These routes are **not** a provider
plug-in in the upstream OpenBB Platform image on port 6900. The history route
is disabled until `BROADCAST_APPLICATION_ID`, `BROADCAST_LOGIN`, and
`BROADCAST_PASSWORD` are supplied to the companion. Set them only with a
licensed Agência Estado (AE) Broadcast Datafeed account. Keep secrets out of
Git. Keep the companion bound to localhost or behind an authorized gateway;
enabling a licensed feed does not grant redistribution rights.

```bash
docker compose -f docker-compose.brazil.yml up --build -d
curl --fail-with-body --get http://127.0.0.1:6901/broadcast/equity/price/historical \
  --data-urlencode symbol=PETR4 \
  --data-urlencode start_date=2026-01-01 \
  --data-urlencode end_date=2026-01-31
```

The response has `provider: "broadcast"` and `results` containing daily
`date,symbol,open,high,low,close,volume`. Dates are inclusive, use São Paulo
market dates, and are returned in chronological order. `volume` maps to the
feed's traded `quantity`, not its financial turnover field. Non-trading
dates are not invented; adjustment conventions are those of the upstream
feed. No WebSocket, streaming, or order functionality is enabled.
The adapter uses the [official Broadcast SDK reference](https://sdk.aebroadcast.com.br/).
Automated tests use synthetic responses and do not validate live entitlements.

### Connecting the terminal

Set `BRAZIL_API_URL` in the terminal container to the Brazilian API origin
(for example `http://host.docker.internal:6901` on Docker Desktop, or
`http://127.0.0.1:6901` when both processes use host networking). The
terminal's Data Explorer reads the live OpenAPI schemas from both services;
it does not load every endpoint definition into a model prompt.
