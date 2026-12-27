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
- `NEO4J_PASSWORD`
- `QDRANT_API_KEY`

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

The API does not expose a project creation endpoint, so register a project and API key in PostgreSQL using `PostgresStore`:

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
