# WorkflowCapture

WorkflowCapture turns a browser demonstration into a validated workflow with typed inputs. Its first verified milestone uses the native Dolibarr 22.0.5 interface to search for a customer, edit contact details, and verify the saved state.

The engineering prototype includes a Playwright recorder, a Pydantic workflow schema, compiler adapters, and a deterministic Playwright executor. The runtime accepts generic browser actions with semantic selectors, conditions, branches, and evidence. Dolibarr selectors, Compose configuration, seed scripts, and verification stay in the demo and benchmark directories.

```mermaid
flowchart LR
    A[Browser demonstration] --> B[Redacted event export]
    B --> C[Structured compiler]
    C --> D[Validated workflow v1]
    D --> E[Reviewed Playwright execution]
    E --> F[Browser evidence]
    E --> G[Independent Dolibarr REST read-back]
```

## Verified Dolibarr benchmark

| Check | Observed result |
| --- | --- |
| Capture | 16 events with 10 direct interactions |
| Raw replay | 11 dispatched actions after the demo record was reset through the browser. REST confirmed the restored town. |
| Live compilation | GPT-5.6-Luna produced 12 validated actions and six required string parameters. The compiler used 8,352 reported raw tokens and took 26.527 seconds on its successful invocation. Earlier attempts failed structured validation. |
| Replay with new inputs | Five of five synthetic customers changed as intended. REST confirmed that the other customer records stayed unchanged on every run. |
| Invalid input | Missing company name was rejected before browser activity. REST snapshots matched before and after. |

This run used one application version and one workflow. The five browser runs took 1.856 to 2.303 seconds each including action evidence and excluding model compilation. The observations cover only the seeded local data and the tested interface state. See the [recording](benchmarks/dolibarr/observed/recording.json), [live workflow](benchmarks/dolibarr/observed/live-workflow.json), and [verification report](benchmarks/dolibarr/observed/verification.json).

![Native Dolibarr customer card after the demonstrated contact update](benchmarks/dolibarr/observed/customer.png)

## Run the demo

Use Python 3.10 or newer, Docker Compose, and a local Chromium installation managed by Playwright. Start and seed the [Dolibarr demo](demo-environments/dolibarr/README.md). Then run these commands from the repository root.

```sh
python -m pip install -e '.[test]'
python -m playwright install chromium
python -m pytest -q

demo_dir="$HOME/.local/share/workflowcapture-private"
out=artifacts/dolibarr
bench=benchmarks.dolibarr.dolibarr_benchmark

python -m "$bench" capture --env-file "$demo_dir/dolibarr.env" --output-dir "$out"
python -m "$bench" replay --env-file "$demo_dir/dolibarr.env" \
  --recording "$out/dolibarr-recording.json"

python -m "$bench" verify --env-file "$demo_dir/dolibarr.env" \
  --api-key-file "$demo_dir/dolibarr-api-key" \
  --workflow benchmarks/dolibarr/observed/live-workflow.json \
  --customer "Blue Fern Studio" --approved --variant 1 \
  --output "$out/blue-fern.json" --evidence-dir "$out/evidence"
```

Run the same verification for Cedar Quay Systems, Dune Harbor Retail, Elm Grove Materials, and Fox Meadow Works. Use an unused integer for `--variant` to make repeated runs observable. Add `--invalid` to exercise required-input rejection and compare before and after snapshots. To compile a fresh workflow, use a configured local Pi with authorized access to Luna.

```sh
python -m "$bench" compile --env-file "$demo_dir/dolibarr.env" \
  --recording "$out/dolibarr-recording.json" --output "$out/live-workflow.json"
```

The schema is available through `Workflow.model_json_schema()` in `workflowcapture.schema`. Deterministic tests use synthetic fixtures and require no paid model access.

## Scope and security

- The browser recorder filters common credential fields and sensitive query parameters. Review exported content before sharing it. Screenshots may contain visible business information.
- The runtime requires approval for workflows declared as writes and avoids retrying declared side effects. The test deployment assumes an isolated local browser context with authorized origins. It does not provide production browser containment or generic exactly-once execution.
- The web application, browser extension, service API and storage, GraphRAG, repair review, cross-application demo, and held-out benchmark are still incomplete.
