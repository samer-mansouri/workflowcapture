# Retrieval Evaluation on Real Applications (Dolibarr & EspoCRM)

## Scope and Corpus

This evaluation compares vector-only retrieval (`QdrantCapabilities.search`) against graph-enhanced retrieval (`CapabilityRetrieval.application_evidence`, which adds bounded Neo4j `:REQUIRES` traversal up to `traversal_depth=2`) at **`limit=4`** across capabilities ingested exclusively from **real applications**:

- **Dolibarr (`http://127.0.0.1:18681`)**: 4 workflows (33 capabilities)
  - `dolibarr_benchmark_observed` (`e1dd5c05-c6f2-43bc-8fb0-c0f4f9f7486f`, *Update a company contact record*, 12 actions) — from [live-workflow.json](../benchmarks/dolibarr/observed/live-workflow.json)
  - `doli_create_thirdparty` (`create_partner_record`, *Create Partner Record*, 9 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
  - `doli_create_contact` (`create_contact_card`, *Create Contact Card*, 7 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
  - `doli_create_product` (`create_product_workflow`, *Create Product Workflow*, 5 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
- **EspoCRM (`http://127.0.0.1:18682`)**: 5 workflows (43 capabilities)
  - `espocrm_benchmark_executed` (`espocrm-account-update`, *Update a synthetic EspoCRM account*, 11 actions) — executed live via [espocrm_benchmark.py](../benchmarks/espocrm/espocrm_benchmark.py)
  - `espo_create_account` (`account_creation_workflow`, *Create New Account*, 8 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
  - `espo_update_account_ui` (`automate_account_update`, *Automate Account Update*, 8 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
  - `espo_create_contact` (`create_contact_workflow`, *Create New Contact*, 8 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
  - `espo_create_lead` (`b31974db_377c_4b85_bbe2_2bf013436099`, *create_lead_workflow*, 8 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)

**Corpus size caveat:** The corpus is small (**9 workflows**, **76 capabilities**, and **72 `:REQUIRES` edges** total across both applications, with **12 queries** in each evaluation set). Individual query shifts noticeably affect aggregate averages, so per-query gains and regressions are reported in full below.

## Changes Evaluated (Old vs. New Code)

1. **Deterministic GraphRAG score and tie-breaking (`workflowcapture/retrieval/graphrag.py`, `workflowcapture/knowledge/graph.py`)**:
   - Each `(seed, capability)` path is scored with its own path depth (`seed_score / (1 + 0.05 * path_depth)`) instead of applying `min(depth)` across paths to `max(seed_scores)` from another seed.
   - Equal-score ties are broken deterministically by `-own_vector_score` (using Qdrant `scores_for_keys` with the cached query vector when a neighbour was outside top-`limit` baseline), then `depth`, then `edge_type`, and hashed `key` last.
2. **Templated `navigate` URL `origin` inheritance (`workflowcapture/knowledge/graph.py`)**:
   - When `navigate` uses a templated URL without a concrete HTTP/HTTPS authority (such as `${account_url}` in `espocrm-account-update`), `capability_rows` inherits the last known `origin` instead of resetting `origin` to `""`. Unsafe or credentialed non-templated URLs still reset `origin` to `""`.
   - Under the old code, only 36 of 43 EspoCRM capabilities had `origin = "http://127.0.0.1:18682"` and 7 had `""`. Under the new code, all 43 EspoCRM capabilities have `origin = "http://127.0.0.1:18682"` (0 empty origins).
3. **Workflow-action version collapsing (`workflowcapture/retrieval/graphrag.py`, `workflowcapture/knowledge/graph.py`)**:
   - Multiple versions of the same `(project, origin, workflow_id, action_id)` collapse to the latest version (ordered by version, `learned_order`, `learned_at`) while preserving the latest version's provenance without crossing `project` or `origin` boundaries. All 9 workflows in the real corpus have distinct `workflow_id` values, so collapsing is verified separately in live and unit checks.

## Evaluation Protocol and Query Sets

Both old and new code were run against live OpenAI `text-embedding-3-small` (`dimensions=256`), Neo4j, and Qdrant in isolated task-scoped project namespaces (`graph-ranking-fix-old*` and `graph-ranking-fix-new*`, cleaned up afterwards) across two query sets:

1. **Frozen Set (`real_queries.json`)** — unmodified; SHA-256 `802718d46cc246fe139cd16a651cf8798d9c10583fa1899617d6cf3006e75b0a` (12 queries: 6 Dolibarr, 6 EspoCRM).
2. **New Held-Out Set (`real_queries_new.json`)** — written and committed before any live runs; SHA-256 `9c1b6fac29a63c970d988e2f9cdea88b198f2d379be7db225d9945e9bc41a195` (12 queries: 6 Dolibarr, 6 EspoCRM).

## Frozen Query Set Results (`real_queries.json`, `limit=4`)

### Aggregate Comparison (Old vs. New)

| Code | Mode | Mean Recall | Mean Prec@4 | Mean MRR | Recall W / L / T | Prec@4 W / L / T | Rank W / L / T |
|---|---|---:|---:|---:|---|---|---|
| Old | Vector-Only | 0.5486 | 0.4583 | 0.3316 | — | — | — |
| Old | Graph-Enhanced | 0.5764 | 0.4792 | 0.3495 | 1 / 0 / 11 | 1 / 0 / 11 | 2 / 2 / 8 |
| New | Vector-Only | 0.5486 | 0.4583 | 0.3177 | — | — | — |
| New | Graph-Enhanced | 0.6042 | 0.5000 | 0.3472 | 2 / 0 / 10 | 2 / 0 / 10 | 3 / 1 / 8 |

### Frozen Set by Application (Old -> New)

| Application | Queries | Old V/G Recall | New V/G Recall | Old V/G Prec@4 | New V/G Prec@4 | Old V/G MRR | New V/G MRR |
|---|---:|---:|---:|---:|---:|---:|---:|
| `http://127.0.0.1:18681` (Dolibarr) | 6 | 0.6111 / 0.6667 | 0.6111 / 0.7222 | 0.4583 / 0.5000 | 0.4583 / 0.5417 | 0.3680 / 0.4039 | 0.3680 / 0.4271 |
| `http://127.0.0.1:18682` (EspoCRM) | 6 | 0.4861 / 0.4861 | 0.4861 / 0.4861 | 0.4583 / 0.4583 | 0.4583 / 0.4583 | 0.2951 / 0.2951 | 0.2673 / 0.2673 |

### Frozen Set Per-Query Comparison (`V -> G`)

| Query ID | Old R (V -> G) | Old P@4 (V -> G) | Old MRR (V -> G) | Old Outcome (R/P/Rank) | New R (V -> G) | New P@4 (V -> G) | New MRR (V -> G) | New Outcome (R/P/Rank) |
|---|---:|---:|---:|---|---:|---:|---:|---|
| `q01_doli_save_company_update` | 0.5000 -> 0.5000 | 0.2500 -> 0.2500 | 0.1667 -> 0.1667 | tie / tie / tie | 0.5000 -> 0.5000 | 0.2500 -> 0.2500 | 0.1667 -> 0.1667 | tie / tie / tie |
| `q02_doli_open_company_edit` | 1.0000 -> 1.0000 | 0.5000 -> 0.5000 | 0.6250 -> 0.7500 | tie / tie / **win** | 1.0000 -> 1.0000 | 0.5000 -> 0.5000 | 0.6250 -> 0.7500 | tie / tie / **win** |
| `q03_doli_search_company_list` | 0.3333 -> 0.6667 | 0.2500 -> 0.5000 | 0.3333 -> 0.5000 | **win** / **win** / **win** | 0.3333 -> 0.6667 | 0.2500 -> 0.5000 | 0.3333 -> 0.5000 | **win** / **win** / **win** |
| `q04_doli_create_partner` | 0.3333 -> 0.3333 | 0.2500 -> 0.2500 | 0.1667 -> 0.1111 | tie / tie / **loss** | 0.3333 -> 0.6667 | 0.2500 -> 0.5000 | 0.1667 -> 0.2500 | **win** / **win** / **win** |
| `q05_doli_create_contact` | 0.7500 -> 0.7500 | 0.7500 -> 0.7500 | 0.4583 -> 0.4583 | tie / tie / tie | 0.7500 -> 0.7500 | 0.7500 -> 0.7500 | 0.4583 -> 0.4583 | tie / tie / tie |
| `q06_doli_create_product` | 0.7500 -> 0.7500 | 0.7500 -> 0.7500 | 0.4583 -> 0.4375 | tie / tie / **loss** | 0.7500 -> 0.7500 | 0.7500 -> 0.7500 | 0.4583 -> 0.4375 | tie / tie / **loss** |
| `q07_espo_create_account` | 0.5000 -> 0.5000 | 0.5000 -> 0.5000 | 0.3750 -> 0.3750 | tie / tie / tie | 0.5000 -> 0.5000 | 0.5000 -> 0.5000 | 0.2083 -> 0.2083 | tie / tie / tie |
| `q08_espo_update_account_notes` | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | tie / tie / tie | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | tie / tie / tie |
| `q09_espo_search_account` | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | tie / tie / tie | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | tie / tie / tie |
| `q10_espo_create_contact` | 0.7500 -> 0.7500 | 0.7500 -> 0.7500 | 0.4583 -> 0.4583 | tie / tie / tie | 0.7500 -> 0.7500 | 0.7500 -> 0.7500 | 0.4583 -> 0.4583 | tie / tie / tie |
| `q11_espo_create_lead` | 0.6667 -> 0.6667 | 0.5000 -> 0.5000 | 0.4167 -> 0.4167 | tie / tie / tie | 0.6667 -> 0.6667 | 0.5000 -> 0.5000 | 0.4167 -> 0.4167 | tie / tie / tie |
| `q12_espo_login_gate` | 1.0000 -> 1.0000 | 1.0000 -> 1.0000 | 0.5208 -> 0.5208 | tie / tie / tie | 1.0000 -> 1.0000 | 1.0000 -> 1.0000 | 0.5208 -> 0.5208 | tie / tie / tie |

## New Query Set Results (`real_queries_new.json`, `limit=4`)

### Aggregate Comparison (Old vs. New)

| Code | Mode | Mean Recall | Mean Prec@4 | Mean MRR | Recall W / L / T | Prec@4 W / L / T | Rank W / L / T |
|---|---|---:|---:|---:|---|---|---|
| Old | Vector-Only | 0.5694 | 0.4375 | 0.3761 | — | — | — |
| Old | Graph-Enhanced | 0.5833 | 0.4375 | 0.3461 | 3 / 3 / 6 | 3 / 3 / 6 | 4 / 4 / 4 |
| New | Vector-Only | 0.7153 | 0.5417 | 0.4768 | — | — | — |
| New | Graph-Enhanced | 0.7570 | 0.5625 | 0.4948 | 4 / 3 / 5 | 4 / 3 / 5 | 5 / 4 / 3 |

### New Set by Application (Old -> New)

| Application | Queries | Old V/G Recall | New V/G Recall | Old V/G Prec@4 | New V/G Prec@4 | Old V/G MRR | New V/G MRR |
|---|---:|---:|---:|---:|---:|---:|---:|
| `http://127.0.0.1:18681` (Dolibarr) | 6 | 0.8611 / 0.8333 | 0.8611 / 0.8889 | 0.6250 / 0.5833 | 0.6250 / 0.6250 | 0.5648 / 0.4722 | 0.5648 / 0.5787 |
| `http://127.0.0.1:18682` (EspoCRM) | 6 | 0.2778 / 0.3333 | 0.5695 / 0.6250 | 0.2500 / 0.2917 | 0.4583 / 0.5000 | 0.1875 / 0.2199 | 0.3889 / 0.4109 |

### New Set Per-Query Comparison (`V -> G`)

| Query ID | Old R (V -> G) | Old P@4 (V -> G) | Old MRR (V -> G) | Old Outcome (R/P/Rank) | New R (V -> G) | New P@4 (V -> G) | New MRR (V -> G) | New Outcome (R/P/Rank) |
|---|---:|---:|---:|---|---:|---:|---:|---|
| `nq01_doli_company_address_fields` | 1.0000 -> 1.0000 | 0.7500 -> 0.7500 | 0.6111 -> 0.6111 | tie / tie / tie | 1.0000 -> 1.0000 | 0.7500 -> 0.7500 | 0.6111 -> 0.6111 | tie / tie / tie |
| `nq02_doli_verify_company_email` | 0.5000 -> 1.0000 | 0.2500 -> 0.5000 | 0.5000 -> 0.4167 | **win** / **win** / **loss** | 0.5000 -> 1.0000 | 0.2500 -> 0.5000 | 0.5000 -> 0.7500 | **win** / **win** / **win** |
| `nq03_doli_partner_location_details` | 1.0000 -> 0.6667 | 0.7500 -> 0.5000 | 0.6111 -> 0.5000 | **loss** / **loss** / **loss** | 1.0000 -> 1.0000 | 0.7500 -> 0.7500 | 0.6111 -> 0.5833 | tie / tie / **loss** |
| `nq04_doli_partner_contact_channels` | 1.0000 -> 0.6667 | 0.7500 -> 0.5000 | 0.5833 -> 0.4167 | **loss** / **loss** / **loss** | 1.0000 -> 0.6667 | 0.7500 -> 0.5000 | 0.5833 -> 0.4167 | **loss** / **loss** / **loss** |
| `nq05_doli_contact_card_phone_email` | 1.0000 -> 0.6667 | 0.7500 -> 0.5000 | 0.5833 -> 0.2778 | **loss** / **loss** / **loss** | 1.0000 -> 0.6667 | 0.7500 -> 0.5000 | 0.5833 -> 0.5000 | **loss** / **loss** / **loss** |
| `nq06_doli_open_product_form` | 0.6667 -> 1.0000 | 0.5000 -> 0.7500 | 0.5000 -> 0.6111 | **win** / **win** / **win** | 0.6667 -> 1.0000 | 0.5000 -> 0.7500 | 0.5000 -> 0.6111 | **win** / **win** / **win** |
| `nq07_espo_benchmark_edit_account_fields` | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | tie / tie / tie | 1.0000 -> 0.7500 | 1.0000 -> 0.7500 | 0.5208 -> 0.4583 | **loss** / **loss** / **loss** |
| `nq08_espo_benchmark_save_verify_email` | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | tie / tie / tie | 1.0000 -> 1.0000 | 0.5000 -> 0.5000 | 0.7500 -> 0.7500 | tie / tie / tie |
| `nq09_espo_new_account_contact_info` | 0.5000 -> 0.5000 | 0.5000 -> 0.5000 | 0.3125 -> 0.3750 | tie / tie / **win** | 0.2500 -> 0.5000 | 0.2500 -> 0.5000 | 0.2500 -> 0.3125 | **win** / **win** / **win** |
| `nq10_espo_contact_person_name` | 0.6667 -> 1.0000 | 0.5000 -> 0.7500 | 0.5000 -> 0.6111 | **win** / **win** / **win** | 0.6667 -> 1.0000 | 0.5000 -> 0.7500 | 0.5000 -> 0.6111 | **win** / **win** / **win** |
| `nq11_espo_create_lead_person` | 0.5000 -> 0.5000 | 0.5000 -> 0.5000 | 0.3125 -> 0.3333 | tie / tie / **win** | 0.5000 -> 0.5000 | 0.5000 -> 0.5000 | 0.3125 -> 0.3333 | tie / tie / **win** |
| `nq12_espo_open_account_from_search` | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | tie / tie / tie | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | 0.0000 -> 0.0000 | tie / tie / tie |

## Observed Improvements, Regressions, and Limitations

1. **Improvements from fixing score inheritance and tie-breaking**:
   - On `q04_doli_create_partner`, fixing score inheritance prevented `fill_phone` from displacing `fill_partner_name` (`2 -> 2` instead of `2 -> 3`) and allowed `navigate_create_form` to enter at rank 4, flipping `q04` from a rank loss to a win on recall, precision@4, and MRR.
   - On `nq02_doli_verify_company_email`, `verify_saved_email` remained rank 1 instead of losing to `save_company_record` via key-hash tie-breaking, flipping MRR from a loss (`0.5000 -> 0.4167`) to a win (`0.5000 -> 0.7500`).
   - On `nq03_doli_partner_location_details`, `fill_zipcode` remained rank 1 and all 3 expected fields remained in top 4 (`R 0.6667 -> 1.0000`), and `nq05` MRR improved from `0.2778` to `0.5000`.
2. **Improvements and regressions from `origin` inheritance on templated `navigate` URLs**:
   - All 7 previously unscoped `espocrm-account-update` actions now inherit `http://127.0.0.1:18682`, raising `new_set` EspoCRM mean recall from `0.2778 / 0.3333` (old V/G) to `0.5695 / 0.6250` (new V/G) and making `nq07` and `nq08` retrievable.
   - Honest side effect: making `espocrm-account-update` actions searchable under `18682` introduced competing vector matches for two queries targeting `account_creation_workflow`: `q07_espo_create_account` vector MRR dropped (`0.3750 -> 0.2083`) and `nq09_espo_new_account_contact_info` vector recall dropped (`0.5000 -> 0.2500`, though graph traversal recovered `fill_email_address` back to `0.5000`).
3. **Remaining Graph-vs-Vector Regressions**:
   - `q06_doli_create_product` (`MRR 0.4583 -> 0.4375`), `nq03` (`MRR 0.6111 -> 0.5833`), `nq04` (`R 1.0000 -> 0.6667`, `MRR 0.5833 -> 0.4167`), `nq05` (`R 1.0000 -> 0.6667`, `MRR 0.5833 -> 0.5000`), and `nq07` (`R 1.0000 -> 0.7500`, `MRR 0.5208 -> 0.4583`) still regress when a high-scoring vector seed's `:REQUIRES` prerequisite (`depth=1`, scored at `seed_score / 1.05`) outranks a lower-scoring relevant `depth=0` vector match within the fixed `limit=4` budget.
   - `q08`, `q09`, and `nq12` remain at `0.0000` recall because workflow-name token overlap (`"EspoCRM"` + `"account"`) causes Qdrant top-4 to return `espocrm-account-update` login steps rather than `automate_account_update` UI steps.
4. **Live Version Collapsing & Tenant Isolation**:
   - Live ingestion of two revisions of `wf_contact_sync` on `http://127.0.0.1:18682`, one revision on `http://127.0.0.1:18681`, and one revision in a second project confirmed `application_evidence` and `retrieve` collapsed the `18682` duplicates to the latest version and its provenance (`ev:v2:save`, `ev:v2:open`) without collapsing across `origin` (`18681` retained) or leaking across `project`.
   - Project namespace isolation checks (`graph-ranking-fix-old*`, `graph-ranking-fix-new*`) returned `0` cross-tenant rows in both Neo4j and Qdrant, and all evaluation namespaces were cleaned up to `0` remaining nodes and points.
