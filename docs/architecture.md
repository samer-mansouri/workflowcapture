# Architecture

WorkflowCapture separates two concerns. A language model interprets a recording once. Everything that touches a live application afterwards is deterministic code working from a reviewed definition.

## Components

```mermaid
flowchart TB
    subgraph Browser
        EXT[Extension]
        WEB[Web application]
    end
    subgraph Stack[Compose stack]
        NGINX[nginx] --> API[FastAPI service]
        API --> PG[(PostgreSQL)]
        API --> KG[(Neo4j + Qdrant)]
        WORKER[Worker<br/>Playwright + Chromium] --> PG
        WORKER --> KG
    end
    EXT -- exported recording --> WEB
    WEB --> NGINX
    API -- compile, embed --> LLM[OpenAI-compatible API]
    WORKER -- repair only --> LLM
    WORKER -- allowed origins only --> APP[Target application]
```

| Component | Code | Responsibility |
| --- | --- | --- |
| Recorder | `workflowcapture/recorder.py`, `apps/browser-extension/` | Turn trusted user events into a redacted event log. Both recorders follow the same selector and redaction rules, and a test compares them. |
| Schema | `workflowcapture/schema.py` | The workflow format: typed parameters, steps, conditions and safety rules. Everything stored or executed passes through it. |
| Compiler | `workflowcapture/compiler.py` | Propose a workflow with a model, then ground it in the recording. |
| Executor | `workflowcapture/executor.py` | Run a workflow on a Playwright page and decide its outcome. |
| API | `workflowcapture/api/app.py` | Projects, recordings, versions, approvals, executions and audit events. |
| Worker | `workflowcapture/api/jobs.py` | Claim queued executions from PostgreSQL and run each one in a fresh browser. |
| Knowledge | `workflowcapture/knowledge/`, `workflowcapture/retrieval/` | Index saved steps in Neo4j and Qdrant for search and repair. |
| Repair | `workflowcapture/recovery/` | Propose a replacement selector from stored evidence and validate it. |

## From recording to workflow

**Recording.** For each interaction the recorder stores the available role, label, text and CSS selectors, and keeps a CSS selector only if it matches exactly one element. It skips password and payment fields, strips credentials from URLs, and ignores origins that were not approved. After a click it also notes when a value the user typed appears on the page, because that is how many applications show that an in-page save worked.

**Compilation.** The model receives the event log and the JSON schema and returns a proposal. The compiler does not trust it:

- Each step must cite a recorded event, and its selectors must come from that event. Selectors the model dropped are restored.
- Navigation may only target origins seen in the recording.
- If the recording changes data, the workflow must be a write that requires review.
- The success condition is derived from the recording rather than taken from the model: the address reached after the save, or the typed values that appeared.

An invalid proposal gets one correction attempt with the validation error. If that also fails, compilation fails.

**Review.** The result is a draft. Saving it creates version 1, and versions never change after that. Passwords are absent from recordings by design, so the reviewer adds a password parameter where a workflow signs in.

## Execution and outcomes

An execution is a row in PostgreSQL that a worker claims in a transaction. The worker opens a new browser context, blocks requests to origins outside the project's list, and runs the steps in order. A run without approval may only read: a network guard blocks every request that would change data.

A run ends in one of three states:

| Status | Meaning |
| --- | --- |
| `succeeded` | Every step ran and, for writes, the page showed evidence of the save that was not there before |
| `failed` | The run stopped before anything could have changed |
| `uncertain` | A write was sent, but its result was not confirmed |

`uncertain` is a deliberate third state. A browser cannot prove that a click it sent was ignored, and repeating it could create a second customer or payment. A step that may have written is therefore never retried, including after a worker crash. Someone checks the application and decides.

## Repair

When a selector stops matching, the worker looks for earlier evidence of the same step: same project, same origin, same kind of action, not a write. The model may choose only among selectors that were actually recorded, and code verifies the choice. The repaired step runs once, and the event timeline shows the failed selector, the replacement and its source. Steps that write are never repaired.

Finding the right evidence is why saved workflows are indexed twice. Qdrant finds steps by meaning, and Neo4j adds their prerequisites and earlier versions. The [retrieval evaluation](retrieval-evaluation.md) measures the difference, which is small on the current data.

## Security

- API keys are stored as salted hashes, and every query is scoped to a project.
- Origins are denied by default. Private and loopback addresses need an explicit flag, and the check covers DNS results.
- Page text, recordings and stored evidence are treated as untrusted data in every prompt.
- Sensitive inputs are masked in responses and events, and removed from the database when a run ends.
- Containers run as unprivileged users, and all published ports bind to loopback.

## Decisions

| Decision | Reason | Cost |
| --- | --- | --- |
| Model at compile time, not at run time | Runs are repeatable, fast and free of model calls | A changed page needs repair or a new recording |
| Ground every step in recorded evidence | A plausible but invented selector could click the wrong control | Steps that were not demonstrated cannot be compiled |
| Three outcomes instead of two | An unconfirmed write must not look like success or be retried | Someone has to resolve `uncertain` runs |
| PostgreSQL as the job queue | One durable store for jobs, results and audit events, and nothing else to operate | Lower throughput than a message broker, which browser jobs do not need |
| Neo4j and Qdrant together | Repair needs relationships and earlier versions as well as similarity | Two more services to operate |
