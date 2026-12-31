# Evaluation

This page describes what was measured, how, and what does not work yet. All data is synthetic, and all applications ran locally.

Every result below was checked in the target application through its own API. A run counts as passed only if WorkflowCapture reported `succeeded`, the expected record has exactly the submitted values, and no other record changed.

## Acceptance scenario

One recorded demonstration, five new customers, six deliberate failures and one repair, run through the deployed API and worker against Dolibarr 22.0.5. The runner is [`benchmarks/acceptance`](../benchmarks/acceptance/run.py) and its output is in [`observed`](../benchmarks/acceptance/observed/report.json).

The demonstration had 13 clicks and inputs (18 events with navigation). `gpt-4.1` compiled it into 14 steps and 9 parameters in 11.2 seconds, using 8,793 tokens. A password parameter was then added for the sign-in.

| Customer | Reported | Records added | Wrong fields | Time |
| --- | --- | ---: | ---: | ---: |
| Juniper Creek Foods | `succeeded` | 1 | 0 | 3.1 s |
| Atelier Beauséjour | `succeeded` | 1 | 0 | 2.6 s |
| Northwind & Sons Logistics | `succeeded` | 1 | 0 | 2.6 s |
| Kestrel Data GmbH | `succeeded` | 1 | 0 | 3.1 s |
| Sidi Marine Services | `succeeded` | 1 | 0 | 2.6 s |

A sixth customer was created with a version whose selectors for one navigation step no longer matched. The worker repaired `click_new_customer` from an earlier version and stored one correct record in 11.7 seconds.

| Deliberate failure | Result | Data changed |
| --- | --- | --- |
| Required input missing | HTTP 422 | no |
| Write without approval | HTTP 409 | no |
| Invalid workflow definition | HTTP 422 | no |
| Input refused by Dolibarr | `uncertain` | no |
| Sign-in rejected, so an unexpected page | `uncertain` | no |
| Save button missing | `uncertain` | no |

A rejected sign-in ends as `uncertain` when the compiler marked the sign-in click as a possible write, as it did here, and as `failed` when it did not. Both have been seen in repeated runs. The model makes that choice, and neither outcome can be mistaken for success.

## Eight workflows on two applications

Each workflow was recorded once, compiled once with `gpt-4.1`, used without manual edits, and run with five sets of new values.

| Workflow | Application | Success is confirmed by | Tokens | Mean run | Passed |
| --- | --- | --- | ---: | ---: | ---: |
| Create customer | Dolibarr | address of the new record | 4,066 | 0.58 s | 5 / 5 |
| Update customer | Dolibarr | address of the record | 5,146 | 1.84 s | 5 / 5 |
| Create product | Dolibarr | address of the new record | 3,433 | 0.73 s | 5 / 5 |
| Look up customer | Dolibarr | read only | 3,333 | 0.82 s | 5 / 5 |
| Create account | EspoCRM | address of the new record | 4,110 | 1.19 s | 5 / 5 |
| Update account | EspoCRM | saved values on the page | 4,697 | 2.24 s | 5 / 5 |
| Create contact | EspoCRM | address of the new record | 4,133 | 1.15 s | 5 / 5 |
| Look up account | EspoCRM | read only | 3,448 | 1.01 s | 5 / 5 |

All eight compiled on the first attempt, in 4.8 to 9.7 seconds. Each workflow was also run with a missing input and without approval, and both were refused before a browser opened. For the six writes, the application or the workflow's own input rules refused an invalid value, no data changed, and no run reported success.

**What changed since the previous version.** It confirmed 35 of these 40 runs. The EspoCRM update keeps the same address when it saves, so all five of those runs ended as `uncertain` although the data had been stored. The recorder now captures the saved values that appear on the page, and the compiler uses them as the success condition.

These two applications were used during development. The numbers show that the approach works on them, not how it does on an unknown application.

## An application not used during development

Kanboard was kept out of development. The plan was fixed and the engine frozen before the first run.

| Workflow | First run | Rerun with the current version | Records correct in Kanboard |
| --- | ---: | ---: | --- |
| Create project | 3 / 3 | 3 / 3 | yes |
| Create task | 0 / 3 | 0 / 3, `uncertain` | yes |
| Edit task | 0 / 3 | 0 / 3, `uncertain` | yes |
| Find task | did not compile | 3 / 3 | read only |
| **Confirmed** | **3 / 12** | **6 / 12** | |

- **Tasks are saved but not confirmed.** Kanboard closes its dialog and reloads the same address, so the page offers no evidence that the current rules accept. The runs are correctly reported as `uncertain`, but someone has to check them.
- **The search workflow failed to compile the first time.** Kanboard's search box already contains `status:open`, so the recorded search text differed from the task name in the result link. The model used one parameter for both, and validation rejected it twice. In the rerun it chose two parameters. No change targeted this, so the outcome may vary between compilations.

Nothing was adjusted for Kanboard between the two runs. Results are in [`observed`](../benchmarks/held_out/observed/summary.json) and [`observed_rerun`](../benchmarks/held_out/observed_rerun/summary.json).

## Durability

These checks were made on the deployed stack for the previous release.

| Situation | Result |
| --- | --- |
| Stack restarted | Workflows, runs and events unchanged |
| Worker killed after a write, then restarted | `uncertain` after 339 seconds, one record, no repeat |

## Retrieval

Search and repair use Neo4j in addition to vector search. On 24 queries over nine real workflows, adding the graph raised mean recall at four results from 0.55 to 0.60 on one query set and from 0.72 to 0.76 on the other. The sets are small and some queries got worse, so this is an indication rather than proof. Details are in the [retrieval evaluation](retrieval-evaluation.md).

## What these results do not show

- Behaviour on remote or heavily scripted applications, or under load. Everything ran on one machine with one worker.
- Reliability over time. Each workflow ran five times in a short period, against one version of each application.
- Compilation reliability. Each workflow was compiled once per evaluation, and model output varies.

## Reproduce

The acceptance scenario is described in the [README](../README.md#try-it). For the eight workflows, start and seed both [demo](../demo-environments/dolibarr/README.md) [applications](../demo-environments/espocrm/README.md), then:

```sh
settings=~/.config/workflowcapture
harness() {
  python -m benchmarks.cross_app.harness --run-tag RUN1 --output-dir artifacts/cross_app \
    --dolibarr-env "$settings/dolibarr.env" --dolibarr-api-key-file "$settings/dolibarr-api-key" \
    --espocrm-env "$settings/espocrm.env" "$@"
}
export OPENAI_API_KEY=<key>
for step in seed record compile verify summarize; do harness "$step"; done
```

Use a new `--run-tag` for each run. Do not run two Dolibarr or two EspoCRM workflows at the same time, because the harness checks that no other record changes.

For Kanboard:

```sh
docker compose -p wc-held-out -f benchmarks/held_out/compose.yml up -d --wait
export KANBOARD_USERNAME=admin KANBOARD_PASSWORD=admin
for step in seed record compile verify summarize; do
  python -m benchmarks.held_out.harness --output-dir artifacts/held_out "$step"
done
docker compose -p wc-held-out -f benchmarks/held_out/compose.yml down -v
```
