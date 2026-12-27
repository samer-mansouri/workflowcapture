# Retrieval Evaluation on Real Applications (Dolibarr & EspoCRM)

## Scope and Corpus

This evaluation compares vector-only retrieval (`QdrantCapabilities.search`) against graph-enhanced retrieval (`CapabilityRetrieval.application_evidence`, which adds bounded Neo4j `:REQUIRES` traversal up to `traversal_depth=2`) at the **same result limit (`limit=4`)** across capabilities ingested exclusively from **real applications**:

- **Dolibarr (`http://127.0.0.1:18681`)**: 4 workflows (33 capabilities)
  - `dolibarr_benchmark_observed` (`e1dd5c05-c6f2-43bc-8fb0-c0f4f9f7486f`, *Update a company contact record*, 12 actions) — from [live-workflow.json](file:///home/samer/.local/share/workflowcapture-private/worktrees/graphrag/benchmarks/dolibarr/observed/live-workflow.json)
  - `doli_create_thirdparty` (`create_partner_record`, *Create Partner Record*, 9 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
  - `doli_create_contact` (`create_contact_card`, *Create Contact Card*, 7 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
  - `doli_create_product` (`create_product_workflow`, *Create Product Workflow*, 5 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
- **EspoCRM (`http://127.0.0.1:18682`)**: 5 workflows (43 capabilities total; 36 scoped to `http://127.0.0.1:18682` and 7 with empty origin)
  - `espocrm_benchmark_executed` (`espocrm-account-update`, *Update a synthetic EspoCRM account*, 11 actions) — executed live via [espocrm_benchmark.py](file:///home/samer/.local/share/workflowcapture-private/worktrees/graphrag/benchmarks/espocrm/espocrm_benchmark.py)
  - `espo_create_account` (`account_creation_workflow`, *Create New Account*, 8 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
  - `espo_update_account_ui` (`automate_account_update`, *Automate Account Update*, 8 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
  - `espo_create_contact` (`create_contact_workflow`, *Create New Contact*, 8 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)
  - `espo_create_lead` (`b31974db_377c_4b85_bbe2_2bf013436099`, *create_lead_workflow*, 8 actions) — recorded live with `Recorder` and compiled with `OpenAICompatibleProvider` (`gpt-4o`)

Total ingested corpus in project namespace `graph-real-corpus`: **9 workflows**, **76 capabilities**, and **72 `:REQUIRES` edges** created strictly through normal `CapabilityRetrieval.learn` ingestion (no manual graph edges written by the evaluation script). All synthetic-application fixtures (`synthetic-ops.example.test`) were removed from [evaluate_live.py](file:///home/samer/.local/share/workflowcapture-private/worktrees/graphrag/infrastructure/retrieval/evaluate_live.py).

## Frozen Query Plan

The 12 natural user queries (6 for Dolibarr, 6 for EspoCRM) and their expected capability keys were fixed in [real_queries.json](file:///home/samer/.local/share/workflowcapture-private/worktrees/graphrag/infrastructure/retrieval/real_queries.json) **before** executing any retrieval run and were not modified afterwards.

- **Query plan SHA-256**: `802718d46cc246fe139cd16a651cf8798d9c10583fa1899617d6cf3006e75b0a`
- **Embedding model**: OpenAI `text-embedding-3-small` (`dimensions=256`, 25 batches, 1,346 total tokens)
- **Result limit**: `4` for both vector baseline and graph-enhanced evidence (`traversal_depth=2`)

## Aggregate Results (`limit=4`)

| Metric | Vector-Only | Graph-Enhanced | Delta | Wins / Losses / Ties |
|---|---:|---:|---:|---|
| Mean Recall | 0.5486 | 0.5764 | +0.0278 | 1 / 0 / 11 |
| Mean Precision@4 | 0.4583 | 0.4792 | +0.0209 | 1 / 0 / 11 |
| Mean Reciprocal Rank (MRR) | 0.3316 | 0.3495 | +0.0179 | 2 / 2 / 8 |

### Breakdown by Application

| Application | Queries | Vector Recall | Graph Recall | Vector Precision@4 | Graph Precision@4 | Vector MRR | Graph MRR | Recall W/L/T |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `http://127.0.0.1:18681` (Dolibarr) | 6 | 0.6111 | 0.6667 | 0.4583 | 0.5000 | 0.3680 | 0.4039 | 1 / 0 / 5 |
| `http://127.0.0.1:18682` (EspoCRM) | 6 | 0.4861 | 0.4861 | 0.4583 | 0.4583 | 0.2951 | 0.2951 | 0 / 0 / 6 |

Depth `>= 1` prerequisites absent from the vector baseline were surfaced in 4 queries (`q02_doli_open_company_edit`, `q03_doli_search_company_list`, `q04_doli_create_partner`, `q05_doli_create_contact`), with `max_depth_observed = 1`.

## Per-Query Results (Recall, Precision, and Rank)

MRR is the mean reciprocal rank (`1 / rank` if present in top 4, else `0`) over all expected keys for the query. Ranks show `vector_rank -> graph_rank` (`-` means absent from top 4).

| Query ID | App | Vector Recall | Graph Recall | Vector Prec@4 | Graph Prec@4 | Vector MRR | Graph MRR | First Hit Rank (V -> G) | Expected Key Ranks (`action: V -> G`) | Outcome (R / P / Rank) |
|---|---|---:|---:|---:|---:|---:|---:|---|---|---|
| `q01_doli_save_company_update` | Dolibarr | 0.5000 | 0.5000 | 0.2500 | 0.2500 | 0.1667 | 0.1667 | `3 -> 3` | `save_company_record: - -> -`, `fill_email: 3 -> 3` | tie / tie / tie |
| `q02_doli_open_company_edit` | Dolibarr | 1.0000 | 1.0000 | 0.5000 | 0.5000 | 0.6250 | 0.7500 | `1 -> 1` | `open_edit_form: 1 -> 2`, `open_company_record: 4 -> 1` | tie / tie / **win** |
| `q03_doli_search_company_list` | Dolibarr | 0.3333 | 0.6667 | 0.2500 | 0.5000 | 0.3333 | 0.5000 | `1 -> 1` | `submit_company_search: - -> -`, `fill_company_search: 1 -> 1`, `open_company_list: - -> 2` | **win** / **win** / **win** |
| `q04_doli_create_partner` | Dolibarr | 0.3333 | 0.3333 | 0.2500 | 0.2500 | 0.1667 | 0.1111 | `2 -> 3` | `click_save: - -> -`, `fill_partner_name: 2 -> 3`, `navigate_create_form: - -> -` | tie / tie / **loss** |
| `q05_doli_create_contact` | Dolibarr | 0.7500 | 0.7500 | 0.7500 | 0.7500 | 0.4583 | 0.4583 | `1 -> 1` | `click_save: - -> -`, `fill_job_position: 2 -> 3`, `fill_first_name: 1 -> 1`, `fill_last_name: 3 -> 2` | tie / tie / tie |
| `q06_doli_create_product` | Dolibarr | 0.7500 | 0.7500 | 0.7500 | 0.7500 | 0.4583 | 0.4375 | `1 -> 1` | `click_create_product: - -> -`, `fill_product_price: 3 -> 4`, `fill_product_label: 1 -> 1`, `fill_product_reference: 2 -> 2` | tie / tie / **loss** |
| `q07_espo_create_account` | EspoCRM | 0.5000 | 0.5000 | 0.5000 | 0.5000 | 0.3750 | 0.3750 | `1 -> 1` | `click_save: - -> -`, `fill_account_description: 1 -> 1`, `fill_website_url: 2 -> 2`, `fill_account_name: - -> -` | tie / tie / tie |
| `q08_espo_update_account_notes` | EspoCRM | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | `- -> -` | `click_save_button: - -> -`, `fill_phone_number: - -> -`, `fill_account_notes: - -> -`, `click_edit_button: - -> -` | tie / tie / tie |
| `q09_espo_search_account` | EspoCRM | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | 0.0000 | `- -> -` | `click_account_link: - -> -`, `click_search_button: - -> -`, `fill_account_search: - -> -` | tie / tie / tie |
| `q10_espo_create_contact` | EspoCRM | 0.7500 | 0.7500 | 0.7500 | 0.7500 | 0.4583 | 0.4583 | `1 -> 1` | `click_save: - -> -`, `fill_city: 1 -> 1`, `fill_phone: 2 -> 3`, `fill_email: 3 -> 2` | tie / tie / tie |
| `q11_espo_create_lead` | EspoCRM | 0.6667 | 0.6667 | 0.5000 | 0.5000 | 0.4167 | 0.4167 | `1 -> 1` | `click_save: - -> -`, `fill_position: 4 -> 4`, `fill_company_name: 1 -> 1` | tie / tie / tie |
| `q12_espo_login_gate` | EspoCRM | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.5208 | 0.5208 | `1 -> 1` | `submit_login: 1 -> 3`, `fill_password: 4 -> 2`, `fill_login: 2 -> 1`, `open_login: 3 -> 4` | tie / tie / tie |

## Project Namespace Isolation Verification

Isolation was verified against both an empty namespace (`graph-real-corpus-isolated`) and a second populated namespace (`graph-real-corpus-tenant-b` containing only `dolibarr_benchmark_observed`):

- `graph-real-corpus-isolated`: `0` Dolibarr vector rows, `0` Dolibarr graph rows, `0` EspoCRM vector rows, `0` EspoCRM graph rows, `0` rows from direct `graph.evidence(isolated_project, [foreign_seed])`.
- `graph-real-corpus-tenant-b`: `0` EspoCRM vector rows, `0` EspoCRM graph rows, `0` rows from direct `graph.evidence(populated_second_project, [foreign_seed])` using a `graph-real-corpus` seed key.

## Observed Behavior and Limitations

1. **Modest positive gain concentrated in one prerequisite-chain query (`q03`)**: On `q03_doli_search_company_list`, vector-only returned `fill_company_search` plus unrelated `fill_town` / `fill_partner_name` fields; graph traversal followed `fill_company_search -[:REQUIRES]-> open_company_list` at `depth=1` (`0.5009 / 1.05 = 0.4771`) and promoted `open_company_list` to rank 2, increasing recall from `0.3333` to `0.6667` and precision@4 from `0.2500` to `0.5000`. Across the 6 EspoCRM queries, graph retrieval produced **zero gain** over vector-only (6 ties on recall, precision, and MRR).
2. **Score inheritance causes two rank losses (`q04`, `q06`)**: In `CapabilityRetrieval.application_evidence`, each candidate node receives `vector_score = max(seed_scores)` across all vector seeds that reach it—even at `depth=0`. When a lower-ranked vector seed (`fill_phone` in `q04`, `navigate_to_create_product` in `q06`) is reachable via `:REQUIRES` from the rank-1 seed, it inherits the rank-1 seed's score (`0.6777` in `q04`, `0.5817` in `q06`), creating exact score ties broken lexicographically by hashed `cap.key` and pushing `fill_partner_name` (`2 -> 3`) and `fill_product_price` (`3 -> 4`) down.
3. **Backward-only `:REQUIRES` edges do not recover downstream save actions**: `capability_rows` creates `step[i] -[:REQUIRES]-> step[i-1]`. When vector search retrieves intermediate `fill_*` actions, backward traversal surfaces earlier form-opening prerequisites (`navigate_to_create_card` in `q05`, `open_company_list` in `q03`), not subsequent save clicks (`click_save`, `save_company_record`, `click_create_product`).
4. **Templated `navigate` URLs reset `origin` during ingestion**: In `espocrm_benchmark.py`, `open_account` uses `url="${account_url}"`. Because `capability_rows` resets `origin` to `""` when a `navigate` URL has no HTTP scheme, 7 of 11 actions (`open_account` through `saved_email`) are stored with `origin=""` and are excluded by `QdrantCapabilities.search(..., origin=application)` and `MATCH (app:Application {origin:$application})`.
5. **Workflow-name token bias in `q08` and `q09`**: `espocrm_benchmark.py` names its workflow `"Update a synthetic EspoCRM account"`, whereas the OpenAI-compiled `espo_update_account_ui` workflow is named `"Automate Account Update"`. Queries mentioning `"EspoCRM"` and `"account"` (`q08`, `q09`) matched the 4 login capabilities of `espocrm-account-update` in Qdrant top-4 (`0.6353`–`0.7193`) instead of the UI account-update capabilities, resulting in `0.0000` recall for both vector and graph retrieval.
