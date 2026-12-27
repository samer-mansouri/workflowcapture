# WorkflowCapture Core Deployment

This guide covers running the core WorkflowCapture stack with Docker Compose. The core stack includes PostgreSQL, Neo4j, Qdrant, a one-shot versioned migration job, the FastAPI service, a standalone Playwright Chromium worker, and the web frontend (`apps/web`). It does not include or depend on Dolibarr or EspoCRM.

## Architecture and entry points

| Service | Image / Dockerfile | Entry point | User | Default loopback port |
| --- | --- | --- | --- | --- |
| `postgres` | `postgres:16.4-alpine` (digest-pinned) | Official Postgres entrypoint | `70:70` | `127.0.0.1:15432` |
| `neo4j` | `neo4j:5` (digest-pinned) | Official Neo4j entrypoint | `7474:7474` | `127.0.0.1:27474`, `127.0.0.1:27687` |
| `qdrant` | `qdrant/qdrant:v1.12.6-unprivileged` (digest-pinned) | Official Qdrant entrypoint | `1000:1000` | `127.0.0.1:27333` |
| `migrate` | `Dockerfile.api` | `python infrastructure/deploy/migrate.py` -> `workflowcapture.api.postgres:run_migrations` | `10001:10001` | None |
| `api` | `Dockerfile.api` | `uvicorn workflowcapture.api.app:app --host 0.0.0.0 --port 8000` | `10001:10001` | `127.0.0.1:18000` |
| `worker` | `Dockerfile.worker` | `python infrastructure/deploy/worker.py` -> `workflowcapture.api.jobs:JobWorker` | `10001:10001` | None |
| `web` | `Dockerfile.web` | Nginx serving `/usr/share/nginx/html` and proxying `/v1/`, `/health`, `/ready` to `api:8000` | `101:101` | `127.0.0.1:18080` |

Note: `workflowcapture/api/jobs.py` and `workflowcapture/api/postgres.py` expose library APIs (`JobWorker`, `StoreJobRepository`, `run_migrations`) without `__main__` blocks, so `infrastructure/deploy/worker.py` and `infrastructure/deploy/migrate.py` provide their container entry points.

## Configuration

Copy `.env.example` to `.env` and set non-empty values for all required credentials:

```sh
cp .env.example .env
```

Required variables (Compose refuses to start if any are unset or empty):

- `POSTGRES_PASSWORD`
- `NEO4J_PASSWORD` (forwarded to `neo4j` via `NEO4J_AUTH` and to `api` via `WC_NEO4J_PASSWORD`)
- `QDRANT_API_KEY` (forwarded to `qdrant` via `QDRANT__SERVICE__API_KEY` and to `api` via `WC_QDRANT_KEY`)

Variables passed to the `api` container (names taken directly from `workflowcapture/api/app.py` and `workflowcapture/api/services.py`):

- `WORKFLOWCAPTURE_DATABASE_URL`: PostgreSQL connection string for `PostgresStore`.
- `WORKFLOWCAPTURE_WORKER_ENABLED`: `"false"` in the API container so execution is handled exclusively by the standalone `worker` service.
- `OPENAI_API_KEY` (optional): Required only for recording compilation (`/v1/recordings/{id}/compile`) and capability knowledge indexing/search (`/v1/recordings`, `/v1/capabilities/search`). When omitted or empty, the API starts normally and `/v1/recordings/{id}/compile` returns HTTP `503` (`compiler_unconfigured`: `"compiler provider API key is not configured"`).
- `WORKFLOWCAPTURE_OPENAI_BASE_URL` / `OPENAI_BASE_URL` (optional): OpenAI-compatible base URL override (defaults in code to `https://api.openai.com/v1`).
- `WORKFLOWCAPTURE_COMPILER_MODEL`: Compiler model name (Compose defaults to `gpt-4.1`, the model used in [the evaluation](evaluation.md)).
- `WORKFLOWCAPTURE_COMPILER_TIMEOUT`: Compiler HTTP timeout in seconds (defaults to `60`).
- `WORKFLOWCAPTURE_EMBEDDING_MODEL`: Embedding model name for Qdrant capability indexing/search (defaults to `text-embedding-3-small`).
- `WORKFLOWCAPTURE_EMBEDDING_DIMENSIONS`: Embedding vector size (defaults to `256`).
- `WORKFLOWCAPTURE_QDRANT_URL`: `http://qdrant:6333`.
- `WC_QDRANT_KEY`: Populated from `QDRANT_API_KEY` and sent as the `api-key` header by `QdrantCapabilities`.
- `WORKFLOWCAPTURE_NEO4J_URL`: `http://neo4j:7474`.
- `WORKFLOWCAPTURE_NEO4J_USER`: Neo4j username (defaults to `neo4j`).
- `WC_NEO4J_PASSWORD`: Populated from `NEO4J_PASSWORD` and sent with HTTP Basic authentication by `Neo4jKnowledge`.

Variables passed to the `worker` container (`infrastructure/deploy/worker.py`):

- `WORKFLOWCAPTURE_DATABASE_URL`: PostgreSQL connection string for `StoreJobRepository`.
- `WORKFLOWCAPTURE_WORKER_HEARTBEAT_PATH`: Heartbeat file path checked by the worker healthcheck (defaults to `/tmp/worker-heartbeat`).
- `WORKFLOWCAPTURE_CHROMIUM_ARGS` (optional): Space-separated extra Chromium launch flags.
- The same `OPENAI_*`, embedding, Qdrant and Neo4j variables as the API, plus `WORKFLOWCAPTURE_REPAIR_MODEL` (defaults to `gpt-4.1`): used to repair a failed non-writing step from stored evidence and to record run outcomes. Without `OPENAI_API_KEY`, runs work but failed steps are not repaired.

API authentication and execution origins are stored per project in PostgreSQL (`projects.api_key_hash`, `projects.allowed_origins`, `projects.allow_private_origins`) rather than global API environment variables. The `web` service proxies `/v1/` on the same origin through Nginx (`infrastructure/deploy/nginx.conf`).

Optional port and network overrides (all ports bind exclusively to `127.0.0.1`): `POSTGRES_HOST_PORT`, `NEO4J_HTTP_PORT`, `NEO4J_BOLT_PORT`, `QDRANT_HTTP_PORT`, `API_PORT`, `WEB_PORT`, `WC_DEPLOY_SUBNET`.

Validate the rendered Compose configuration before building:

```sh
docker compose config --quiet
```

## Build and start

Build one image at a time to keep host memory usage bounded:

```sh
docker compose build api
docker compose build worker
docker compose build web
```

Start the full stack and wait for health checks:

```sh
docker compose up -d --wait
docker compose ps
```

## Bootstrap a project and verify the API

The API does not expose a project creation endpoint, so register a project and API key in PostgreSQL using `PostgresStore` (set `PROJECT_API_KEY` to at least 16 characters):

```sh
docker compose exec -T -e BOOTSTRAP_PROJECT_ID=demo-project -e BOOTSTRAP_API_KEY="$PROJECT_API_KEY" api \
  python -c "import os; from workflowcapture.api.postgres import PostgresStore; s = PostgresStore(os.environ['WORKFLOWCAPTURE_DATABASE_URL']); s.add_project(os.environ['BOOTSTRAP_PROJECT_ID'], 'Demo Project', os.environ['BOOTSTRAP_API_KEY']); s.close()"
```

Verify health, frontend serving, create a workflow recording, and read it back:

```sh
curl -fsS http://127.0.0.1:18000/health
curl -fsS http://127.0.0.1:18000/ready
curl -fsS http://127.0.0.1:18080/health
curl -fsS http://127.0.0.1:18080/ | grep -q "WorkflowCapture"

curl -fsS -X POST http://127.0.0.1:18000/v1/recordings \
  -H "X-Project-ID: demo-project" \
  -H "Authorization: Bearer $PROJECT_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"workflow":{"version":"1","id":"smoke-wf","name":"Smoke Workflow","objective":"Verify API persistence","risk":"read","review_required":false,"actions":[{"id":"open","kind":"navigate","url":"https://example.org","side_effect":false}]}}'

curl -fsS http://127.0.0.1:18000/v1/workflows/smoke-wf/versions/1 \
  -H "X-Project-ID: demo-project" \
  -H "Authorization: Bearer $PROJECT_API_KEY"
```

When `OPENAI_API_KEY` is configured, saving a workflow indexes its capabilities into Neo4j and Qdrant (`knowledge.status == "indexed"`), and `/v1/capabilities/search` returns ranked capability matches. Without `OPENAI_API_KEY`, `POST /v1/recordings/{id}/compile` returns HTTP `503` with `compiler provider API key is not configured`.

## Containerized worker reaching target applications

Inside the `worker` container, `127.0.0.1` and `localhost` refer to the worker container's own loopback interface, not the host machine. In addition, `JobWorker` and `validate_allowed_origins` fail closed: a project must have explicit `allowed_origins`, and private/loopback/link-local/`.internal`/`.local` hosts are blocked by default (`allow_private_origins=False`).

### Option 1: Opt-in external Docker network (containerized target applications)

Use the opt-in Compose override [`infrastructure/deploy/compose.target-network.yml`](../infrastructure/deploy/compose.target-network.yml) to attach only the `worker` container to an operator-named external Docker network while keeping `api`, `postgres`, `neo4j`, `qdrant`, and `web` on the stack's `default` network:

```sh
WC_TARGET_NETWORK=<target-docker-network> \
  docker compose -f compose.yml -f infrastructure/deploy/compose.target-network.yml up -d --wait
```

Target the application using its container or service hostname on that external network (for example `http://<target-service-or-container>`), not `127.0.0.1`. Because Docker bridge addresses are RFC1918 private IPs, explicitly allowlist the target origin on the project with `allow_private_origins=True` (private-address blocking stays on by default for all other projects):

```sh
docker compose exec -T \
  -e BOOTSTRAP_PROJECT_ID=demo-project \
  -e TARGET_ORIGIN="http://<target-service-or-container>" \
  api python -c "import os; from workflowcapture.api.postgres import PostgresStore; s = PostgresStore(os.environ['WORKFLOWCAPTURE_DATABASE_URL']); s.set_project_origins(os.environ['BOOTSTRAP_PROJECT_ID'], [os.environ['TARGET_ORIGIN']], allow_private_origins=True); s.close()"
```

### Option 2: Target application running directly on the host

If the target application runs natively on the host OS rather than in a Docker network:

1. Bind or reverse-proxy the target application on the Docker bridge gateway IP (or non-loopback host interface reachable from Docker containers). An application listening exclusively on host `127.0.0.1` cannot be reached from inside a bridge-networked container even with `host.docker.internal`.
2. In an operator-local Compose override, map `host.docker.internal:host-gateway` via `extra_hosts` on the `worker` service (or target the reachable bridge gateway origin).
3. Explicitly allowlist `http://host.docker.internal:<port>` (or the gateway origin) on the specific project with `allow_private_origins=True`, because `.internal` hostnames and private gateway IPs are rejected when `allow_private_origins=False`.

## Re-run migrations and verify persistence

Migrations are tracked in `schema_migrations` and can be re-applied safely:

```sh
docker compose run --rm migrate
```

Restart the API and database services and confirm data remains persisted in the named volumes:

```sh
docker compose restart postgres api
docker compose up -d --wait postgres api
curl -fsS http://127.0.0.1:18000/v1/workflows/smoke-wf/versions/1 \
  -H "X-Project-ID: demo-project" \
  -H "Authorization: Bearer $PROJECT_API_KEY"
```

## Tear down

Stop containers while keeping named volumes:

```sh
docker compose down
```

Stop containers and delete the project's named volumes:

```sh
docker compose down -v
```
