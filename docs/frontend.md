# WorkflowCapture Frontend (`apps/web`)

React + TypeScript + Vite web application for managing the full WorkflowCapture lifecycle against the v1 HTTP API.

## Architecture and Screens

- **Project connection (`src/components/ProjectSetup.tsx`)**: Authenticates with `X-Project-ID` and `Authorization: Bearer <token>` against `GET /v1/workflows` and stores credentials in `sessionStorage` for the active browser tab.
- **Workflows (`src/components/WorkflowList.tsx`, `src/components/WorkflowDetail.tsx`, `src/components/VersionCompare.tsx`)**:
  - Lists workflows from `GET /v1/workflows` and version history via `GET /v1/workflows/{workflow_id}/versions`.
  - Renders the ordered action graph, a generated parameter input form (`string`, `integer`, `number`, `boolean`, `choices`, length/pattern hints, `timeout_seconds`), and an explicit confirmation dialog before dispatching `risk: "write"` or `review_required: true` workflows (`POST /v1/workflows/{workflow_id}/versions/{version}/executions`).
  - Edits workflow metadata, risk, parameters, steps, and selectors (`src/components/ActionEditor.tsx`), saves new versions via `POST /v1/workflows/{workflow_id}/versions`, displays server `422` validation errors, and compares any two saved versions side by side.
- **Recordings & compiler (`src/components/Recording.tsx`)**:
  - Imports exported browser extension recordings (file upload or JSON paste) via `POST /v1/recordings/raw` and lists persisted raw recordings (`GET /v1/recordings/raw`, `GET /v1/recordings/raw/{recording_id}`).
  - Previews server-redacted recording events.
  - Compiles a raw recording via `POST /v1/recordings/{recording_id}/compile` with progress indicator, model/token usage, compiler decisions, warnings, and provider error/unavailable handling (`503 compiler_unconfigured`, `502 compiler_failed`).
  - Opens the compiled draft in the workflow editor and saves validated workflows via `POST /v1/recordings`, displaying returned knowledge ingestion status.
- **Executions (`src/components/ExecutionList.tsx`, `src/components/ExecutionMonitor.tsx`)**:
  - Lists and filters project executions via `GET /v1/executions` (`workflow_id`, `workflow_version`, `status`).
  - Polls active executions (`GET /v1/executions/{execution_id}` / `GET /v1/executions/{execution_id}/events`), stops on terminal states (`succeeded`, `failed`, `cancelled`, `uncertain`), renders an explicit warning for `uncertain` outcomes, and displays the sequenced event timeline including recovery events (failed selector, proposed repair, and cited evidence).
- **Capability search (`src/components/CapabilitySearch.tsx`)**:
  - Queries `GET /v1/capabilities/search` and renders GraphRAG results (depth, score, vector score, seed keys, prerequisites, references, selectors) beside the dense vector baseline.
- **Audit log (`src/components/AuditLog.tsx`)**:
  - Displays project audit events via `GET /v1/audit-events`.

## Configuration

- `VITE_API_BASE_URL`: Optional API base URL prefix (defaults to empty string for same-origin proxy).
- `WORKFLOWCAPTURE_API_PROXY`: Vite dev server proxy target for `/v1`, `/health`, and `/ready` (defaults to `http://127.0.0.1:8000`).

## Development and Verification

Run from `apps/web`:

```bash
npm ci
npm test
npm run build
```
