# Selector Repair and Safe Replay Recovery

`workflowcapture.recovery` coordinates evidence-grounded selector repair and side-effect-safe workflow replay across `workflowcapture.executor`, `workflowcapture.knowledge.graph`, and `workflowcapture.retrieval.graphrag`.

## Capability Metadata and Ingestion

When workflows are persisted through `CapabilityRetrieval.learn(project, workflow, explanations)` and `Neo4jKnowledge.learn(...)`, each `Capability` node stores:

- `project`: tenant namespace identifier.
- `kind`: action kind (`navigate`, `click`, `fill`, `select`, `read_text`, `extract`, `wait`, `assert`, `assign`, `branch`).
- `side_effect`: boolean indicating whether the action mutates external state.
- `origin`: canonical HTTP(S) origin inherited from the preceding `navigate` action.

Retrieval queries (`Neo4jKnowledge.evidence` and `CapabilityRetrieval.retrieve`) return `kind`, `side_effect`, `origin`, `project`, and `selectors` without defaulting missing properties to safe values. Existing graph namespaces ingested before `side_effect` persistence must be re-ingested through `learn()` before they can supply repair evidence.

## Grounded Repair Rules

`RecoveryRuntime.propose(workflow, action, error, *, origin=None)` retrieves candidate evidence off the event loop via `asyncio.to_thread` and enforces safety both **before prompting** the model and inside `validate_repair(...)`:

- **Read-only target only**: `executor.execute` only invokes recovery when `not action.side_effect` and `action.kind` is one of `click`, `fill`, `select`, `read_text`, or `extract`.
- **Valid page origin**: repair requires a valid HTTP(S) `origin` matching the active page; missing or invalid origins are refused.
- **Project scope**: every retrieved evidence item must belong to the target `project`.
- **Explicit non-side-effect evidence**: capability `side_effect` must be strictly `False`. `True` or missing/`None` metadata is refused.
- **Compatible action kind**:
  - `click` accepts `click`
  - `fill` accepts `fill`
  - `select` accepts `select`
  - `read_text` and `extract` accept `read_text` or `extract`
  - missing or incompatible `kind` is refused.
- **Same origin**: capability `origin` must canonically match the active page origin.
- **Grounded selectors**: `evidence_refs` must be nonempty and present in the filtered safe evidence, and every proposed selector must match a selector observed on the cited evidence reference with no duplicates.

### Untrusted Prompt Handling

`RecoveryRuntime.propose` sanitizes control characters and bounds untrusted text (`workflow_objective`, `untrusted_failure`, evidence descriptions, and references) inside a structured JSON payload labeled as untrusted data. `OpenAIRepairProvider.propose` instructs the model to treat selector text, evidence descriptions, objectives, and failure strings strictly as untrusted data rather than instructions, and constrains the response via OpenAI strict `json_schema` enums for `action_id`, `evidence_refs`, and exact `selectors`.

## Executor Dispatch and Replay Ledger

In `workflowcapture.executor.execute`:

- **Shared post-dispatch checks**: both normal action execution and repaired action execution run through `_dispatch_action(...)`, which executes the action, waits for `action.postcondition` if defined, enforces the page origin allowlist (`_origin(page.url)` in `allowed_origins` or `about:blank`), and records successful dispatches in `ReplayLedger`.
- **Completed writes**: if a `side_effect=True` action is already recorded in `ReplayLedger.completed_writes` (and not in `unresolved_writes`), replay skips re-dispatching it, emits a `replay_blocked` event marked `satisfied=True`, and treats it as satisfying downstream `depends_on` references.
- **Unresolved writes**: if a `side_effect=True` action was attempted with an uncertain or failed outcome (`ReplayLedger.unresolved_writes`), replay refuses to re-dispatch it, stops execution immediately before later actions run, and returns `ExecutionResult(status="uncertain", ...)`.
- **Worker/API integration**: `workflowcapture.api.jobs.JobWorker` wires per-project `RecoveryRuntime` instances via `recovery_hook` (`ProjectRecoveryHook` when Neo4j, Qdrant, and `OPENAI_API_KEY` are configured, off otherwise), persists recovery events (`repaired`, `proposed`, `failed`, `uncertain`) to `execution_events`, exposes them through `/v1/executions/{execution_id}` and `/v1/executions/{execution_id}/events`, calls `Neo4jKnowledge.record_outcome` after each run, and treats `"uncertain"` as a terminal execution status alongside `"succeeded"` and `"failed"` without requeuing the job.
- **Same step only**: evidence must belong to the failed step (the same action name). A match from another workflow is accepted only for descriptive names, not automatic ones such as `step_3`. Evidence for a different control on the same page is never offered to the model.
- **Earlier versions**: every stored version of the failed step is read directly from Neo4j, because search returns only the latest version and that is the broken one when an edit caused the failure.
- **Abandoned runs**: the worker checks every 30 seconds for runs whose worker stopped. A run becomes `uncertain` once its claim is older than 310 seconds and is never repeated automatically.
