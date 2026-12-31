# WorkflowCapture

WorkflowCapture turns one browser demonstration into a reusable, parameterized workflow. You perform a task once in a web application; WorkflowCapture records it, compiles it into a typed definition, and runs it again with new data. It reports a save as successful only when the application shows that it happened.

[![CI](https://github.com/samer-mansouri/workflowcapture/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/samer-mansouri/workflowcapture/actions/workflows/ci.yml)

## Why

Repetitive work in CRMs, ERPs and back-office tools often has no usable API. Recorded scripts repeat the exact values of the demonstration, break when a page changes, and usually report "done" as soon as the last click was sent. AI agents that drive a browser are flexible, but they cost a model call per step and can behave differently every time.

WorkflowCapture uses a language model once, to compile the recording. The result is a definition that people can read, review and version, and it runs without a model.

## How it works

```mermaid
flowchart LR
    A[Record<br/>extension or Playwright] --> B[Redacted<br/>event log]
    B --> C[Compile<br/>LLM + validation]
    C --> D[Review and<br/>version]
    D --> E[Run with<br/>new inputs]
    E --> F{Save<br/>confirmed?}
    F -- yes --> G[succeeded]
    F -- no --> H[uncertain]
    E -. stale selector on a<br/>non-writing step .-> I[Repair from<br/>stored evidence]
    I -.-> E
```

- **Record.** A Chromium extension or the Python recorder captures clicks, inputs and navigation with several selectors for each element. Passwords and other sensitive fields are never recorded.
- **Compile.** An OpenAI model proposes steps and parameters. Deterministic code checks the proposal against the recording and rejects selectors or addresses that were never observed.
- **Review.** The web application shows the steps, inputs and warnings. Every edit creates a new version. Before a run that saves data, it shows the values, the site and how the save will be confirmed, and waits for approval.
- **Run.** A background worker executes the workflow in Chromium, restricted to the origins allowed for the project. A write is never repeated automatically.
- **Confirm.** After a save, the worker waits for evidence such as the new record's address or the saved value on the page. Without it, the run ends as `uncertain` instead of `succeeded`.
- **Repair.** If a selector stops matching on a step that does not write, the worker can replace it with one recorded for the same step in an earlier version.

The [architecture guide](docs/architecture.md) explains the components and the reasoning behind them.

![Reviewing the values, the site and the confirmation before approving a run](docs/images/approve-run.png)

Each run is followed step by step, up to the check that confirms the save.

![A finished run with every step done and the save confirmed](docs/images/run-confirmed.png)

## Results

The acceptance scenario signs in to Dolibarr, an open-source ERP, opens the customer form, fills in eight fields and saves. It then onboards five other customers. Every result is checked through Dolibarr's own REST API, not only through the status WorkflowCapture reports.

| Check | Result |
| --- | --- |
| Recording | 13 clicks and inputs, 18 events |
| Compilation | 14 steps and 9 parameters in 11 s, 8,793 tokens |
| Five new customers | 5 of 5 stored with exactly the submitted values, 2.6 to 3.1 s each |
| Invalid or refused actions | 6 of 6 handled correctly, no data changed |
| Outdated selector | Repaired in the same run, one correct record |

The [evaluation](docs/evaluation.md) covers eight workflows on Dolibarr and EspoCRM and a third application that was not used during development, including what failed.

## Try it

You need Docker with Compose, Python 3.10 or newer, and an OpenAI API key.

**1. Start and seed the demo application.** Follow the [Dolibarr demo guide](demo-environments/dolibarr/README.md). It leaves Dolibarr on `http://127.0.0.1:18681` and its settings in `~/.config/workflowcapture`.

**2. Configure and start WorkflowCapture.**

```sh
cp .env.example .env
for name in POSTGRES_PASSWORD NEO4J_PASSWORD QDRANT_API_KEY; do
  sed -i "s/^$name=.*/$name=$(openssl rand -hex 24)/" .env
done
# Now set OPENAI_API_KEY in .env

export WC_TARGET_NETWORK=workflowcapture-dolibarr_default
export COMPOSE_FILE=compose.yml:infrastructure/deploy/compose.target-network.yml
docker compose up -d --build --wait
```

The second Compose file lets the worker reach Dolibarr's container network. If Docker reports that the address pool overlaps, set another range in `WC_DEPLOY_SUBNET` in `.env`; ports can be changed there too.

**3. Create a project** that may automate the demo application. Keep the key it prints.

```sh
docker compose exec -T api python -m workflowcapture.api.manage create-project demo-project \
  --name "Demo project" --origin http://workflowcapture-dolibarr-app-1 --allow-private-origins
```

**4. Run the acceptance scenario.** It takes about two minutes. Add `--headed` to watch the recording.

```sh
python -m pip install -e .
python -m playwright install chromium
export WORKFLOWCAPTURE_PROJECT_KEY=<the printed key>
python -m benchmarks.acceptance.run --env-file ~/.config/workflowcapture/dolibarr.env
```

The recording, the compiled workflow and the report are written to `artifacts/acceptance`.

**5. Explore the result.** Open `http://127.0.0.1:18080` and connect with `demo-project` and its key. Open the workflow to read its steps, then select **Run**, enter your own values, review them and approve. The run page follows each step. **Versions** compares saved versions, and **Runs** keeps every outcome. The [web application guide](docs/frontend.md) describes each page.

| Service | Address |
| --- | --- |
| Web application | `http://127.0.0.1:18080` |
| API and OpenAPI docs | `http://127.0.0.1:18000/docs` |
| Dolibarr demo | `http://127.0.0.1:18681` |

To record your own workflow, build and load the [browser extension](docs/browser-extension.md), then import the exported recording in the web application.

## Development

```sh
python -m pip install -e '.[test]'
python -m playwright install chromium
ruff check .
pytest -q

(cd apps/web && npm ci && npm test && npm run build)
(cd apps/browser-extension && npm ci && npm test)
```

The web application and the extension need Node.js 22. Tests use fixtures and need no API key. Tests for PostgreSQL run when `WORKFLOWCAPTURE_TEST_POSTGRES_URL` points to an empty database.

| Directory | Contents |
| --- | --- |
| `workflowcapture/` | Recorder, compiler, executor, API, worker, retrieval and repair |
| `apps/web/` | React web application |
| `apps/browser-extension/` | Manifest V3 recorder |
| `benchmarks/` | Acceptance scenario, evaluations and their recorded results |
| `demo-environments/` | Dolibarr and EspoCRM with synthetic data |

## Limitations

- WorkflowCapture is a self-hosted prototype. It has project API keys but no user accounts, and one key can both create and approve a run.
- A workflow covers one linear task. Conditions and branches exist in the schema, but the compiler does not infer them from a recording.
- Passwords are never recorded, so sign-in steps need a password parameter added during review.
- A save can only be confirmed if the application shows a new address or the saved values afterwards. Otherwise the run is `uncertain` and someone has to check it.
- Repair covers non-writing steps whose element was recorded in an earlier version. It does not handle a redesigned page.
- Recording depends on Chromium. Files, drag and drop, and content in nested frames are not recorded.

## Documentation

- [Architecture](docs/architecture.md)
- [Deployment](docs/deployment.md)
- [HTTP API](docs/api.md)
- [Workflow format and execution rules](docs/workflow-contract.md)
- [Selector repair](docs/recovery.md)
- [Browser extension](docs/browser-extension.md) and [web application](docs/frontend.md)
- [Evaluation](docs/evaluation.md) and [retrieval evaluation](docs/retrieval-evaluation.md)
