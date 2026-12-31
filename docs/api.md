# WorkflowCapture API Contract (v1)

This document defines the HTTP+JSON contract exposed by `workflowcapture.api` (`create_app`).
All `/v1/*` endpoints are project-scoped and fail closed on authentication or project boundary checks.

## Authentication and Project Scoping

Every `/v1/*` request requires both headers:

- `X-Project-ID`: Nonempty project identifier.
- `Authorization: Bearer <api_key>`: Project API key (minimum 16 characters when provisioned; stored as a cryptographic hash and verified in constant time).

Error responses:

- `401 Unauthorized` (missing headers, empty Bearer token, or non-Bearer `Authorization`), with `WWW-Authenticate: Bearer`:
  ```json
  { "detail": { "code": "unauthorized", "message": "Bearer authentication required" } }
  ```
- `403 Forbidden` (unknown project or invalid token):
  ```json
  { "detail": { "code": "forbidden", "message": "project access denied" } }
  ```

Cross-project resource IDs never leak data from another project and return `404 Not Found`.

## Standard Error Shapes

- FastAPI request schema validation (`422 Unprocessable Entity`), with raw `input` values stripped from `errors`:
  ```json
  { "code": "validation_error", "message": "request validation failed", "errors": [...] }
  ```
- Request body size limits (`413 Payload Too Large`):
  - All endpoints enforce a `1,048,576`-byte (1 MiB) request body limit (`code: "payload_too_large"`), except `POST /v1/recordings/raw`, which enforces `1,050,000` bytes (`code: "recording_too_large"`).
- Application domain/service errors (`400`, `404`, `409`, `413`, `422`, `502`, `503`):
  ```json
  { "detail": { "code": "<error_code>", "message": "<human_message>" } }
  ```

---

## System Endpoints

### `GET /health`
Unauthenticated liveness probe.
- Response `200 OK`: `{"status": "ok"}`

### `GET /ready`
Unauthenticated readiness probe.
- Response `200 OK`: `{"status": "ready"}`

---

## Raw Recordings

### `POST /v1/recordings/raw`
Persist an untrusted raw browser recording (compatible with the browser extension export and `Recorder` export format).
The API validates structure, enforces a `1,000,000`-byte serialized recording limit, and redacts sensitive fields before storage (URL credentials, sensitive query parameters and fragment segments, sensitive `context` keys, and input `value` on sensitive selectors).

- Request body (`RawRecordingCreate`):
  ```json
  {
    "name": "Update company contact",
    "recording": {
      "version": "1",
      "id": "e1dd5c05-c6f2-43bc-8fb0-c0f4f9f7486f",
      "events": [
        {
          "kind": "navigate",
          "url": "http://127.0.0.1:18681/societe/list.php",
          "timestamp": 1798266593.3,
          "context": { "navigation_source": "native" }
        },
        {
          "kind": "fill",
          "url": "http://127.0.0.1:18681/societe/list.php",
          "timestamp": 1798266593.44,
          "selectors": [{ "kind": "css", "value": "#search" }],
          "value": "Alder Ridge Labs"
        }
      ]
    }
  }
  ```
  - `recording.version`: `"1"`
  - `recording.id`: `1..128` chars
  - `recording.events`: `1..5000` events (`kind`: `"navigate" | "click" | "fill" | "select" | "observe"`, `url`: `http`/`https` URL, `timestamp`: finite non-negative number, optional `selectors`, `value`, `context`)
  - `name`: optional `1..256` chars
- Response `201 Created` (`RawRecordingResponse`):
  ```json
  {
    "id": "6f8b37b1-234e-4b88-8b8b-2f73fd25e6f1",
    "recording_id": "e1dd5c05-c6f2-43bc-8fb0-c0f4f9f7486f",
    "version": "1",
    "name": "Update company contact",
    "event_count": 16,
    "size_bytes": 4210,
    "recording": { "version": "1", "id": "...", "events": [...] },
    "created_at": "2026-12-27T10:15:00+00:00"
  }
  ```
- Errors:
  - `413 Payload Too Large` (`code: "recording_too_large"`) when request or serialized recording exceeds `1,000,000` bytes.
  - `422 Unprocessable Entity` on invalid shape.

### `GET /v1/recordings/raw`
List raw recordings belonging to the authenticated project, newest first.

- Query parameters:
  - `limit`: integer `1..500` (default `100`)
  - `offset`: integer `>= 0` (default `0`)
- Response `200 OK` (`RawRecordingListResponse`):
  ```json
  { "items": [ /* RawRecordingResponse */ ] }
  ```

### `GET /v1/recordings/raw/{recording_id}`
Fetch a single raw recording by its persisted `id`.

- Response `200 OK`: `RawRecordingResponse`
- Errors: `404 Not Found` (`code: "not_found"`)

---

## Compilation (Draft Workflow Generation)

### `POST /v1/recordings/{recording_id}/compile`
Compile a persisted raw recording into a validated **draft** Workflow v1 definition using the configured real LLM compiler (`OpenAICompatibleProvider` with `OPENAI_API_KEY`). Recorded page text and retrieval data are treated strictly as untrusted data, and compiler output is always schema-validated against `Workflow` v1. There is never a fake fallback.

- Request body (`CompileRequest`, optional; defaults to `{}`):
  ```json
  {
    "model": "gpt-4o-mini",
    "use_retrieval": true,
    "retrieval_query": "company contact update",
    "retrieval_limit": 5
  }
  ```
- Response `200 OK` (`CompileResponse`):
  ```json
  {
    "recording_id": "6f8b37b1-234e-4b88-8b8b-2f73fd25e6f1",
    "status": "draft",
    "definition": { "version": "1", "id": "...", "name": "...", "objective": "...", "parameters": {}, "outputs": [], "actions": [], "preconditions": [], "postconditions": [], "evidence": [], "risk": "write", "review_required": true },
    "parameters": {
      "company_name": { "type": "string", "required": true, "min_length": 1 }
    },
    "decisions": [
      { "action_id": "fill_search", "explanation": "...", "evidence": ["event 3"] }
    ],
    "warnings": [],
    "usage": { "prompt_tokens": 1200, "completion_tokens": 450, "total_tokens": 1650 },
    "model": "gpt-4o-mini",
    "compiled_at": "2026-12-27T10:15:10+00:00"
  }
  ```
- Errors:
  - `404 Not Found` (`code: "not_found"`): raw recording does not exist in project.
  - `503 Service Unavailable` (`code: "compiler_unconfigured"`): `OPENAI_API_KEY` is missing.
  - `502 Bad Gateway` (`code: "compiler_failed"`): provider request failed, timed out, or returned invalid workflow output.

---

## Workflows and Versions

### `POST /v1/recordings`
Validate and save a Workflow v1 definition as the next monotonically increasing version for `workflow.id` within the project.
When the knowledge graph and vector index are configured (`WORKFLOWCAPTURE_NEO4J_URL`, `WC_NEO4J_PASSWORD`, `WORKFLOWCAPTURE_QDRANT_URL`, `WC_QDRANT_KEY`, `OPENAI_API_KEY`), the saved workflow is ingested into Neo4j and Qdrant. Ingestion failures are surfaced in the `knowledge` status object and `audit_events` without failing or corrupting the saved database version.

- Request body (`WorkflowCreate`):
  ```json
  {
    "workflow": { "version": "1", "id": "update-company", "name": "...", "objective": "...", "actions": [...], "risk": "write", "review_required": true },
    "explanations": { "fill_search": "Searches company by parameterized name" }
  }
  ```
- Response `201 Created` (`WorkflowSaveResponse`):
  ```json
  {
    "id": "update-company",
    "version": 1,
    "definition": { ... },
    "created_at": "2026-12-27T10:16:00+00:00",
    "knowledge": {
      "status": "indexed",
      "revision": "3b9c...",
      "error": null
    }
  }
  ```
  - `knowledge.status`: `"indexed" | "skipped" | "failed"`

### `POST /v1/workflows/{workflow_id}/versions`
Save a new version of `{workflow_id}`. Request body and response match `POST /v1/recordings`; `workflow.id` must equal `{workflow_id}` (`422` `code: "workflow_id_mismatch"` otherwise).

### `GET /v1/workflows`
List all saved workflow versions in the project, ordered by `(id, version)`.

- Response `200 OK` (`WorkflowListResponse`):
  ```json
  { "items": [ /* WorkflowVersionResponse: { id, version, definition, created_at } */ ] }
  ```

### `GET /v1/workflows/{workflow_id}/versions`
List all saved versions of `{workflow_id}` in the project, ordered by `version` ascending.

- Response `200 OK` (`WorkflowListResponse`):
  ```json
  { "items": [ /* WorkflowVersionResponse */ ] }
  ```
- Errors: `404 Not Found` (`code: "not_found"`) when no versions exist for `{workflow_id}` in the project.

### `GET /v1/workflows/{workflow_id}/versions/{version}`
Fetch a specific workflow version.

- Response `200 OK`: `WorkflowVersionResponse`
- Errors: `404 Not Found` (`code: "not_found"`)

---

## Knowledge & Capability Search

### `GET /v1/capabilities/search`
Search indexed workflow capabilities in the authenticated project using GraphRAG retrieval (`CapabilityRetrieval`), returning ranked capabilities with graph and selector provenance.

- Query parameters:
  - `q`: required search query (`1..4000` chars, non-whitespace)
  - `limit`: integer `1..10` (default `5`)
  - `origin`: optional URL origin filter (e.g. `http://127.0.0.1:18681`)
- Response `200 OK` (`CapabilitySearchResponse`):
  ```json
  {
    "query": "update company email",
    "limit": 5,
    "origin": null,
    "items": [
      {
        "key": "<revision>:fill_email",
        "action": "fill_email",
        "description": "Update a company contact record fill email fill",
        "origin": "http://127.0.0.1:18681",
        "project": "my-project",
        "depth": 0,
        "score": 0.84,
        "vector_score": 0.79,
        "provenance": {
          "seed_keys": ["<revision>:fill_email"],
          "prerequisites": ["fill_phone"],
          "references": ["event 14"],
          "selectors": [{ "kind": "css", "value": "#email", "role": null }]
        }
      }
    ],
    "vector_baseline": [
      {
        "id": "...",
        "score": 0.79,
        "payload": { "key": "...", "project": "my-project", "model": "text-embedding-3-small", "origin": "...", "description": "..." }
      }
    ]
  }
  ```
- Errors:
  - `422 Unprocessable Entity` (`code: "invalid_query"`) on blank query.
  - `503 Service Unavailable` (`code: "retrieval_unconfigured"`) when knowledge service is not configured.
  - `502 Bad Gateway` (`code: "retrieval_failed"`) on Neo4j, Qdrant, or embedding error.

---

## Executions and Events

### `POST /v1/workflows/{workflow_id}/versions/{version}/executions`
Validate inputs against the workflow's parameter schema and enqueue an execution job. Write or review-required workflows (`risk: "write"` or `review_required: true`) require `approved: true`, which records `approved_by` and `approved_at` per execution.
The background worker executes only against explicit operator-configured per-project `allowed_origins` (never derived from the workflow, failing closed when unset, and rejecting loopback/private/link-local origins unless `allow_private_origins` is explicitly opted in for the project). Any failure after a side-effect action may have been dispatched is persisted as `uncertain` with durable replay state.
Sensitive keys and credential-like values in execution `inputs`, `outputs`, and event `detail` are redacted (`"[REDACTED]"`) in API responses and persisted outputs/events. Queued and running jobs need the original inputs, so stored inputs are redacted when the run reaches a terminal status.

- Request body (`ExecutionCreate`):
  ```json
  {
    "inputs": { "company_name": "Blue Fern Studio", "email": "demo@example.test" },
    "approved": true,
    "timeout_seconds": 300
  }
  ```
  - `timeout_seconds`: integer `1..300` (default `300`)
- Response `202 Accepted` (`ExecutionResponse`):
  ```json
  {
    "id": "b192...",
    "workflow_id": "update-company",
    "workflow_version": 1,
    "status": "queued",
    "inputs": { ... },
    "outputs": {},
    "error": null,
    "timeout_seconds": 300,
    "approved": true,
    "approved_by": "api-key:9f86d081884c",
    "approved_at": "2026-12-27T10:17:00+00:00",
    "created_at": "2026-12-27T10:17:00+00:00",
    "finished_at": null,
    "events": [
      {
        "id": "...",
        "seq": 1,
        "event_type": "execution",
        "action_id": null,
        "kind": null,
        "status": "queued",
        "error": null,
        "detail": { "workflow_version": 1, "approved": true, "approved_by": "api-key:9f86d081884c", "approved_at": "2026-12-27T10:17:00+00:00" },
        "created_at": "2026-12-27T10:17:00+00:00"
      }
    ]
  }
  ```
- Errors:
  - `404 Not Found` (`code: "not_found"`): workflow version not found.
  - `422 Unprocessable Entity` (`code: "input_invalid"`): invalid or missing inputs.
  - `409 Conflict` (`code: "approval_required"`): `risk == "write"` and `approved` is `false`.

### `GET /v1/executions`
List and filter executions in the authenticated project, newest first.

- Query parameters:
  - `workflow_id`: optional string
  - `workflow_version`: optional integer `>= 1`
  - `status`: optional `"queued" | "running" | "succeeded" | "failed" | "uncertain"`
  - `limit`: integer `1..500` (default `100`)
  - `offset`: integer `>= 0` (default `0`)
- Response `200 OK` (`ExecutionListResponse`):
  ```json
  { "items": [ /* ExecutionResponse */ ] }
  ```

### `GET /v1/executions/{execution_id}`
Fetch a single execution with all persisted execution, action, and recovery events ordered by `seq` ascending.

- Response `200 OK`: `ExecutionResponse`
- Errors: `404 Not Found` (`code: "not_found"`)

### `GET /v1/executions/{execution_id}/events`
Fetch only the persisted event log for `{execution_id}` ordered by `seq` ascending.

- Event `event_type` values:
  - `"execution"`: lifecycle transitions (`queued`, `running`, `succeeded`, `failed`, `uncertain`)
  - `"action"`: action step progress (`started`, `skipped`, `succeeded`, `failed`)
  - `"recovery"`: crash/stale-job recovery (`uncertain`), in-flight selector repair (`repaired`, `failed`), or recovery hook proposals (`proposed`, `failed`)
  - `"knowledge"`: knowledge outcome recording failure notices (`failed`) when `Neo4jKnowledge.record_outcome` errors without rolling back execution status
- Response `200 OK` (`ExecutionEventListResponse`):
  ```json
  { "items": [ /* ExecutionEventResponse */ ] }
  ```
- Errors: `404 Not Found` (`code: "not_found"`)

---

## Audit Events

### `GET /v1/audit-events`
List project audit events, newest first.

- Query parameters:
  - `limit`: integer `1..500` (default `100`)
- Response `200 OK` (`AuditEventListResponse`):
  ```json
  {
    "items": [
      {
        "id": "...",
        "actor": "api-key:9f86d081884c",
        "action": "recording.created",
        "resource_type": "workflow",
        "resource_id": "update-company",
        "detail": { "version": 1 },
        "created_at": "2026-12-27T10:16:00+00:00"
      }
    ]
  }
  ```
