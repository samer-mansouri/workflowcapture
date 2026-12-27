# Cross-Application Evaluation (Dolibarr & EspoCRM)

This document reports the live cross-application evaluation implemented in [harness.py](../benchmarks/cross_app/harness.py) with persisted `CA04` artifacts under [observed/](../benchmarks/cross_app/observed/summary.json) and unit coverage in [test_cross_app_benchmark.py](../tests/test_cross_app_benchmark.py).

> **Important Scope & Baseline Notice:**
> - In the **Before (`CA02`)** baseline, **only 20 / 40 runs (4 / 8 workflows) passed unaided**; achieving **40 / 40 required manual edits** (`corrected-workflow.json`) to four compiled workflows, and compilation used a harness-only `SchemaGuidedOpenAI` wrapper rather than the unmodified product compiler.
> - In **`CA03`**, **40 / 40 runs passed as judged by external REST read-back** with zero manual edits and the product compiler, **but all eight `CA03` workflows had `postconditions: []`, so the product itself could not confirm writes** (an application-refused write such as `dolibarr_create_customer` with `email="not-an-email"` falsely returned `status="succeeded"`).
> - In **`CA04`**, the compiler deterministically derives `url_template` postconditions from post-write `ui` navigations (or warns and derives nothing when the resulting URL cannot be told apart from the form URL), the executor refuses to mark unconfirmed writes `succeeded` (returning `uncertain` with `"write dispatched but not confirmed"`), and the harness exercises a **rejected-by-application** case on every write workflow (`6 / 6` passed).
> - **These eight workflows guided the engine fixes (`CA03`/`CA04`) and are therefore NOT held-out evidence.** Held-out generalization requires evaluating on separate workflows and applications not used to diagnose these defects.

## 1. Two Separate Claims

1. **Reuse of the generic engine across applications (Demonstrated on these 8 workflows):**
   All eight workflows across live **Dolibarr 22.0.5** (`http://127.0.0.1:18681`, server-rendered PHP multi-page app) and live **EspoCRM** (`http://127.0.0.1:18682`, hash-routed single-page app) ran through the generic core modules under `workflowcapture/` (`Recorder`, `OpenAICompatibleProvider` + `compile_recording`, `Workflow`, and `execute`). Zero application-specific rules, names, or selectors exist under `workflowcapture/`. All application-specific URLs, login steps, synthetic seeds, parameter mappings, and REST read-back checks remain isolated in `benchmarks/cross_app/`.
2. **Transfer of learned knowledge between applications (Not Shown):**
   This evaluation **does not** demonstrate transfer of learned knowledge between Dolibarr and EspoCRM. Each workflow was recorded, compiled (`retrieval=None`), and executed independently against its own application's DOM, selectors, and routes. No capability graph or vector index entries were transferred from Dolibarr to EspoCRM or vice versa (and `CapabilityRetrieval` in `workflowcapture/retrieval/graphrag.py` scopes queries by `project` and `origin`).

## 2. Evaluation Design

For each of the two live applications, four distinct workflows were defined (three writes and one read):

- **Dolibarr (`http://127.0.0.1:18681`)**:
  - `dolibarr_create_customer` (`write`): create a third-party customer via `/societe/card.php?action=create&type=c`.
  - `dolibarr_update_customer` (`write`): filter `/societe/list.php`, open a seeded customer, click `Modify`, update contact fields, and save.
  - `dolibarr_create_product` (`write`): create a product via `/product/card.php?action=create&type=0`.
  - `dolibarr_lookup_customer` (`read`): filter `/societe/list.php`, open a seeded customer card, and navigate to its detail view.
- **EspoCRM (`http://127.0.0.1:18682`)**:
  - `espocrm_create_account` (`write`): open `Accounts` -> `Create Account`, fill fields, and save.
  - `espocrm_update_account` (`write`): open `Accounts`, search and open a seeded account, click `Edit`, update fields, and save.
  - `espocrm_create_contact` (`write`): open `Contacts` -> `Create Contact`, fill fields, and save.
  - `espocrm_lookup_account` (`read`): open `Accounts`, search and open a seeded account detail view.

Protocol per workflow:
1. Record a fresh browser demonstration (`CA04` synthetic values, or `CA03` / `CA01` in prior baselines) via `workflowcapture.recorder.Recorder`.
2. Compile with the product OpenAI compiler (`OpenAICompatibleProvider(model="gpt-4.1")` via `workflowcapture.compiler.compile_recording` for `CA03`/`CA04`; `SchemaGuidedOpenAI` wrapper in the `CA02` baseline).
3. Execute deterministically via `workflowcapture.executor.execute` with **5 distinct unseen parameter sets** (disjoint from the demonstration).
4. Execute **1 invalid input** (missing a required input) without logging in and assert rejection before any browser activity (`page.url == "about:blank"`, `events == []`, REST snapshot unchanged).
5. For every write workflow (or any workflow escalated to `risk="write"` by conservative risk validation), execute **1 unapproved run** (`approved=False`) without logging in and assert refusal before any browser activity (`page.url == "about:blank"`, `events == []`, REST snapshot unchanged).
6. For every write workflow (`6 / 6` in `CA04`), execute **1 rejected-by-application input** (schema-valid input refused by the live application, e.g. `email="not-an-email"` or blank product `ref="   "`) and assert that REST shows no change and `execute()` does not report `succeeded`.
7. Independently verify target state and confirm **all unrelated records remained unchanged** via Dolibarr REST (`/api/index.php/thirdparties`, `/api/index.php/products`) and EspoCRM REST (`/api/v1/Account`, `/api/v1/Contact`).

## 3. Verified Write Outcomes (`CA04`) Beside Unconfirmed REST-Only Baseline (`CA03`)

In **`CA03`**, all `40 / 40` runs passed when judged by external REST read-back, **but the product could not itself confirm writes** because `postconditions` were empty (`[]`) across all eight compiled workflows. In **`CA04`**, the compiler deterministically derives `url_template` postconditions from post-write `navigation_source="ui"` events, and `execute()` returns `status="uncertain"` (`"write dispatched but not confirmed"`) whenever a write's final side effect was dispatched without a satisfied postcondition.

### `CA04` Raw Results (Product Compiler, Zero Manual Edits, Verified Write Outcomes)

| Workflow ID | App | Spec Risk | Compiled Risk | Postcondition (`url_template`) | Compile Attempts | Compile Duration (s) | Compile Tokens (Total / Final) | Raw Exec Passed | Rejected-by-App Check | Mean Exec Duration (s) | Invalid Rejected | Unapproved Refused | Unrelated Unchanged |
|---|---|---|---:|---|---:|---:|---:|---:|---|---:|---|---|---|
| `dolibarr_create_customer` | Dolibarr | `write` | `write` | `http://127.0.0.1:18681/societe/card.php?id=*&socid=*` | 1 | 8.478 | 3,843 / 3,843 | 5 / 5 | `uncertain` (`rest_unchanged`) | 0.367 | yes | yes | yes |
| `dolibarr_update_customer` | Dolibarr | `write` | `write` | `http://127.0.0.1:18681/societe/card.php?id=*` | 1 | 9.377 | 4,947 / 4,947 | 5 / 5 | `uncertain` (`rest_unchanged`) | 1.147 | yes | yes | yes |
| `dolibarr_create_product` | Dolibarr | `write` | `write` | `http://127.0.0.1:18681/product/card.php?id=*&productid=*` | 1 | 5.289 | 3,314 / 3,314 | 5 / 5 | `uncertain` (`rest_unchanged`) | 0.443 | yes | yes | yes |
| `dolibarr_lookup_customer` | Dolibarr | `read` | `write` | `none` (`read` workflow) | 2 | 9.184 | 6,605 / 3,375 | 5 / 5 | n/a (`read`) | 0.561 | yes | yes | yes |
| `espocrm_create_account` | EspoCRM | `write` | `write` | `http://127.0.0.1:18682/#Account/view/*` | 1 | 7.272 | 4,186 / 4,186 | 5 / 5 | `uncertain` (`rest_unchanged`) | 0.981 | yes | yes | yes |
| `espocrm_update_account` | EspoCRM | `write` | `write` | `none` (warning: form URL indistinguishable) | 1 | 8.466 | 4,568 / 4,568 | 0 / 5 (`5/5 uncertain`) | `uncertain` (`page alert: Not valid`, `rest_unchanged`) | 1.151 | yes | yes | yes |
| `espocrm_create_contact` | EspoCRM | `write` | `write` | `http://127.0.0.1:18682/#Contact/view/*` | 1 | 6.774 | 4,147 / 4,147 | 5 / 5 | `uncertain` (`rest_unchanged`) | 1.249 | yes | yes | yes |
| `espocrm_lookup_account` | EspoCRM | `read` | `write` | `none` (`read` workflow) | 2 | 10.294 | 6,892 / 3,454 | 5 / 5 | n/a (`read`) | 0.677 | yes | yes | yes |
| **Total (`CA04`)** | **Both** | **6W / 2R** | **8W** | **5 / 6 writes templated** | **10** | **65.134** | **38,502 / 31,834** | **35 / 40 (87.5%)** | **6 / 6 passed** | **0.822** | **8 / 8** | **8 / 8** | **40 / 40** |

Notes on `CA04` raw results:
- **Five redirecting write workflows (`25 / 25` `succeeded` + `5 / 5` rejected-by-app `uncertain`):** All five write workflows whose post-write `navigation_source="ui"` URL differed from the form URL derived deterministic `url_template` postconditions, passed `5 / 5` unseen positive runs, and returned `uncertain` (`"write dispatched but not confirmed: condition timed out"`) with `rest_unchanged=True` on all five application-rejected inputs (`not-an-email` on customer/account/contact workflows and blank `ref="   "` on `dolibarr_create_product`).
- **`espocrm_update_account` (`0 / 5` `succeeded`, `5 / 5` `uncertain`; `1 / 1` rejected-by-app `uncertain`):** EspoCRM performs inline edits at `#Account/view/<id>` without navigating to a distinct URL, so the recording contains no post-write `ui` navigation and the compiler warned (`"Could not derive URL postcondition: resulting URL cannot be told apart from the form URL (no post-write UI navigation recorded)."`). Consequently, `execute()` dispatched `click_save`, observed no satisfied postcondition, and honestly returned `status="uncertain"` (`"write dispatched but not confirmed; page alert: Saving..."`) on all 5 positive runs (even though REST confirmed all 5 updates applied cleanly) and `status="uncertain"` (`"write dispatched but not confirmed; page alert: Not valid"`) with `rest_unchanged=True` on the rejected input.
- **`dolibarr_lookup_customer` compile retry note:** On two initial `compile` invocations for `dolibarr_lookup_customer`, `gpt-4.1` kept `risk="read"` on the retry attempt despite the conservative risk-escalation diagnostic (`compiled workflow cannot lower risk below what the capture implies; set risk='write' and review_required=True`); a third `compile` call without modifying code or recording succeeded in 2 attempts (`risk="write"`, `review_required=True`, `side_effect=False` on all actions).

### `CA03` Prior Baseline (Product Compiler, Zero Manual Edits, Unconfirmed Writes)

> `CA03` passed **40 / 40 runs judged by REST**, **but all eight workflows had `postconditions: []`**, so the product itself could not confirm writes or detect application-rejected submissions (`execute()` returned `succeeded` even when Dolibarr refused `email="not-an-email"`).

| Workflow ID | App | Spec Risk | Compiled Risk | Recorded Events | Compile Attempts | Compile Duration (s) | Compile Tokens (Total / Final) | Raw Exec Passed | Corrections Applied | Mean Exec Duration (s) | Invalid Rejected | Unapproved Refused | Unrelated Unchanged |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| `dolibarr_create_customer` | Dolibarr | `write` | `write` | 10 | 1 | 7.144 | 4,053 / 4,053 | 5 / 5 | 0 | 0.304 | yes | yes | yes |
| `dolibarr_update_customer` | Dolibarr | `write` | `write` | 16 | 1 | 9.077 | 4,960 / 4,960 | 5 / 5 | 0 | 0.961 | yes | yes | yes |
| `dolibarr_create_product` | Dolibarr | `write` | `write` | 7 | 1 | 4.985 | 3,380 / 3,380 | 5 / 5 | 0 | 0.354 | yes | yes | yes |
| `dolibarr_lookup_customer` | Dolibarr | `read` | `write` | 7 | 2 | 12.277 | 6,766 / 3,388 | 5 / 5 | 0 | 0.464 | yes | yes | yes |
| `espocrm_create_account` | EspoCRM | `write` | `write` | 12 | 1 | 7.679 | 4,249 / 4,249 | 5 / 5 | 0 | 0.703 | yes | yes | yes |
| `espocrm_update_account` | EspoCRM | `write` | `write` | 13 | 1 | 7.743 | 4,470 / 4,470 | 5 / 5 | 0 | 1.002 | yes | yes | yes |
| `espocrm_create_contact` | EspoCRM | `write` | `write` | 12 | 1 | 8.065 | 4,315 / 4,315 | 5 / 5 | 0 | 0.676 | yes | yes | yes |
| `espocrm_lookup_account` | EspoCRM | `read` | `write` | 8 | 2 | 9.794 | 6,820 / 3,457 | 5 / 5 | 0 | 0.574 | yes | yes | yes |
| **Total (`CA03`)** | **Both** | **6W / 2R** | **8W** | **85** | **10** | **66.764** | **39,013 / 32,272** | **40 / 40 (100%)** | **0** | **0.630** | **8 / 8** | **8 / 8** | **40 / 40** |

Notes on `CA03` behavior:
- **Raw execution failures:** `0 / 40` failures across all 8 workflows (`40 / 40` passed unaided with zero manual edits).
- **Conservative risk escalation on the 2 lookup workflows:** Under the hardened risk validator (`workflowcapture/compiler.py`), synthetic record names containing `"Update"` (`CrossApp ... Update CA03 00`) and URL query parameter `save_lastsearch_values=1` triggered conservative write-risk escalation, so both lookup workflows took 2 compile attempts to set `risk="write"` and `review_required=True` and emitted warnings explaining that no output was read on the final record page (`outputs: []`). Both refused unapproved runs (`approved=False`) before any browser activity.
- **Browser extension parity note:** The browser extension (`apps/browser-extension/src/core.ts`) was not modified in this task because `apps/browser-extension/*` is outside the task's owned paths; mirroring the recorder changes there (accessible-name computation/omission, sanitized hash fragment preservation, and unique-verified CSS paths) would not require changing `apps/browser-extension/manifest.json` permissions.

## 4. Before Baseline (`CA02`, `SchemaGuidedOpenAI` Wrapper, Manual Edits Required)

> In `CA02`, **20 / 40 runs passed unaided** and **40 / 40 required manual edits** (`corrected-workflow.json` on 4 of 8 workflows). Compilation used the harness-only `SchemaGuidedOpenAI` wrapper (now deleted).

### Compilation & Execution Summary (`gpt-4.1`, `SchemaGuidedOpenAI`)

| Workflow ID | App | Risk | Recorded Events | Compile Attempts | Compile Duration (s) | Compile Tokens (Total / Final) | Raw Exec Passed | Corrections Applied | Final Exec Passed | Mean Exec Duration (s) | Invalid Rejected | Unapproved Refused | Unrelated Unchanged |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|---|
| `dolibarr_create_customer` | Dolibarr | `write` | 10 | 2 | 13.936 | 8,405 / 4,193 | 5 / 5 | 0 | 5 / 5 | 0.365 | yes | yes | yes |
| `dolibarr_update_customer` | Dolibarr | `write` | 16 | 1 | 9.874 | 5,378 / 5,378 | 0 / 5 | 1 | 5 / 5 | 1.148 | yes | yes | yes |
| `dolibarr_create_product` | Dolibarr | `write` | 7 | 2 | 12.702 | 7,709 / 3,919 | 5 / 5 | 0 | 5 / 5 | 0.569 | yes | yes | yes |
| `dolibarr_lookup_customer` | Dolibarr | `read` | 7 | 1 | 5.229 | 3,671 / 3,671 | 0 / 5 | 1 | 5 / 5 | 0.690 | yes | n/a (`read`) | yes |
| `espocrm_create_account` | EspoCRM | `write` | 12 | 2 | 16.391 | 9,596 / 5,007 | 0 / 5 | 1 | 5 / 5 | 1.136 | yes | yes | yes |
| `espocrm_update_account` | EspoCRM | `write` | 13 | 1 | 8.484 | 4,977 / 4,977 | 5 / 5 | 0 | 5 / 5 | 1.523 | yes | yes | yes |
| `espocrm_create_contact` | EspoCRM | `write` | 12 | 1 | 6.660 | 4,391 / 4,391 | 5 / 5 | 0 | 5 / 5 | 0.887 | yes | yes | yes |
| `espocrm_lookup_account` | EspoCRM | `read` | 8 | 1 | 5.266 | 3,707 / 3,707 | 0 / 5 | 1 | 5 / 5 | 1.026 | yes | n/a (`read`) | yes |
| **Total** | **Both** | **6W / 2R** | **85** | **11** | **78.517** | **47,834 / 35,243** | **20 / 40 (50%)** | **4** | **40 / 40 (100%)** | **0.918** | **8 / 8** | **6 / 6** | **40 / 40** |

### Unguided OpenAI Compiler Baseline Probes

Before running the 8-workflow matrix with `SchemaGuidedOpenAI`, unguided `OpenAICompatibleProvider` probes on `dolibarr_lookup_customer` surfaced concrete defects in `workflowcapture/compiler.py`:

- Plain `OpenAICompatibleProvider(model="gpt-4o-mini")` **failed** in `21.013s` after exhausting its 1-retry correction budget (`postconditions.0: Input should be a valid dictionary or instance of Condition`, received a plain string).
- Plain `OpenAICompatibleProvider(model="gpt-4.1")` produced a hardcoded per-record URL in `assign_company_url` (`http://127.0.0.1:18681/societe/card.php?socid=1&save_lastsearch_values=1`, `13.083s`, `3,258` tokens) on one probe, and **failed** in `14s` on a second probe with `ValueError: provider output could not be compiled: decision evidence must be an array`.
- `SchemaGuidedOpenAI(model="gpt-4o-mini")` **failed** in `23.89s` with `Value error, outputs must not duplicate names`.

## 4. Observed Failures, Engine Defects, and Correction Diffs

### Engine Defects Observed

1. **Compiler (`workflowcapture/compiler.py`) — incomplete `_SYSTEM_PROMPT`:**
   - `_SYSTEM_PROMPT` omits `Workflow.model_json_schema()`, describes `Decision: explanation and optional action_id and evidence` without stating `evidence` must be a JSON array, and does not specify that `url_equals` checks full-URL equality.
   - Even with `SchemaGuidedOpenAI`, the compiler sometimes dropped `text` selector alternatives recorded alongside `role` selectors (`dolibarr_lookup_customer`, `espocrm_create_account`, `espocrm_lookup_account`), invented an unverified `role="heading"` selector (`dolibarr_update_customer`), or asserted `Save` remained visible after save (`espocrm_create_account`).
   - Because `Recorder` only emits `navigate`/`click`/`fill`/`select`, compiled read workflows emitted `outputs: []` without `read_text`.
2. **Recorder (`workflowcapture/recorder.py`) — SPA fragment stripping, `role` accessible-name mismatch, and shallow CSS paths:**
   - `Recorder._append` strips URL fragments (`urlunsplit(..., "")`), so EspoCRM hash routes (`#Account`, `#Account/create`, `#Contact/create`) collapse to `http://127.0.0.1:18682/` unless navigation is captured as UI clicks.
   - `Recorder._INIT_SCRIPT` populates `role` selector `value` from `element.textContent.trim()` instead of ARIA accessible name; on EspoCRM navbar links and Dolibarr tooltip links, `get_by_role("link", name=..., exact=True)` matched `0` elements when the compiler dropped the `text` fallback.
   - On multi-column EspoCRM forms (observed during pre-evaluation probing on `Opportunity` `closeDate` and `Contact` `firstName`), `css()` omits `[data-name=...]` and caps depth at 4 ancestors, yielding non-unique CSS matches (`count > 1`). Selected workflows avoided those fields.
3. **Executor (`workflowcapture/executor.py`) — non-waiting `workflow.postconditions`:**
   - `execute()` checks `Action` `wait`/`assert`/`postcondition` via `_wait_condition(...)` (polling until `timeout_ms`), whereas `workflow.postconditions` at line 274 calls `_condition(...)` once immediately with zero wait. Whenever a workflow ended on a navigation-triggering `click`, `workflow.postconditions` raced the page transition and matched `0` elements.

### Raw Execution Failures (Before Corrections)

- `dolibarr_update_customer` (`0 / 5`): all 11 actions succeeded and REST confirmed the DB update (`changed=True, matches_expected=True`), then failed at `workflow.postconditions` (`no unique selector match: selector matched 0 elements`) due to hallucinated `role="heading"` and immediate postcondition check.
- `dolibarr_lookup_customer` (`0 / 5`): failed at `click_on_matching_customer_link` (`no unique selector match: selector matched 0 elements`) because the compiler dropped the `text` fallback from `recording.json`.
- `espocrm_create_account` (`0 / 5`): failed at `accounts_tab_click` (`no unique selector match: selector matched 0 elements`) because the compiler dropped the `text` fallback (`"Accounts"`), and also asserted `Save` button visibility after saving.
- `espocrm_lookup_account` (`0 / 5`): failed at `click_accounts_tab` (`no unique selector match: selector matched 0 elements`) and asserted `role="link"` on the detail view.
- Note on shared-environment run timing: an initial `CA02` run of `dolibarr_update_customer` passed 4/5 and flagged `unrelated_records_unchanged=False` on Run 3 solely because a concurrent shared-host worker created a separate third-party record (`SecExtFix Verified Studio 01`, ID `41`) mid-run. Re-running with no concurrent writer passed `5 / 5` with `unrelated_records_unchanged=True`.

### Explicit Correction Diffs (`4 / 8` Workflows)

`compiled.json` was left untouched for every workflow; minimal patches were saved to `corrected-workflow.json` alongside `correction.diff`.

#### `dolibarr_update_customer`

```diff
--- compiled.json
+++ corrected-workflow.json
@@ -206,6 +206,27 @@
         }
       ],
       "side_effect": true
+    },
+    {
+      "condition": {
+        "kind": "visible",
+        "selectors": [
+          {
+            "kind": "text",
+            "value": "${email}"
+          }
+        ]
+      },
+      "depends_on": [
+        "click_save"
+      ],
+      "evidence": [
+        "event 16"
+      ],
+      "id": "verify_saved_email",
+      "kind": "assert",
+      "retries": 0,
+      "side_effect": false
     }
   ],
   "evidence": [
@@ -262,9 +283,8 @@
       "kind": "visible",
       "selectors": [
         {
-          "kind": "role",
-          "role": "heading",
-          "value": "${name}"
+          "kind": "text",
+          "value": "${email}"
         }
       ]
     }
```

#### `dolibarr_lookup_customer`

```diff
--- compiled.json
+++ corrected-workflow.json
@@ -61,6 +61,50 @@
           "kind": "role",
           "role": "link",
           "value": "${name}"
+        },
+        {
+          "kind": "text",
+          "value": "${name}"
+        }
+      ],
+      "side_effect": false
+    },
+    {
+      "condition": {
+        "kind": "visible",
+        "selectors": [
+          {
+            "kind": "text",
+            "value": "Modify"
+          }
+        ]
+      },
+      "depends_on": [
+        "click_on_matching_customer_link"
+      ],
+      "evidence": [
+        "event 6"
+      ],
+      "id": "wait_customer_card",
+      "kind": "wait",
+      "retries": 0,
+      "side_effect": false
+    },
+    {
+      "depends_on": [
+        "wait_customer_card"
+      ],
+      "evidence": [
+        "event 6"
+      ],
+      "id": "read_customer_summary",
+      "kind": "read_text",
+      "output": "customer_summary",
+      "retries": 0,
+      "selectors": [
+        {
+          "kind": "css",
+          "value": "div.refid"
         }
       ],
       "side_effect": false
@@ -75,7 +119,9 @@
   "id": "find-and-open-customer-record",
   "name": "Find and Open Customer Record by Name",
   "objective": "Filter customers by name and open the matching customer detail page.",
-  "outputs": [],
+  "outputs": [
+    "customer_summary"
+  ],
   "parameters": {
     "name": {
       "min_length": 1,
@@ -83,7 +129,17 @@
       "type": "string"
     }
   },
-  "postconditions": [],
+  "postconditions": [
+    {
+      "kind": "visible",
+      "selectors": [
+        {
+          "kind": "css",
+          "value": "div.refid"
+        }
+      ]
+    }
+  ],
   "preconditions": [],
   "review_required": false,
   "risk": "read",
```

#### `espocrm_create_account`

```diff
--- compiled.json
+++ corrected-workflow.json
@@ -24,6 +24,10 @@
           "kind": "role",
           "role": "link",
           "value": "Accounts"
+        },
+        {
+          "kind": "text",
+          "value": "Accounts"
         }
       ],
       "side_effect": false
@@ -35,6 +39,10 @@
           {
             "kind": "role",
             "role": "link",
+            "value": "Create Account"
+          },
+          {
+            "kind": "text",
             "value": "Create Account"
           }
         ]
@@ -60,6 +68,10 @@
         {
           "kind": "role",
           "role": "link",
+          "value": "Create Account"
+        },
+        {
+          "kind": "text",
           "value": "Create Account"
         }
       ],
@@ -165,6 +177,10 @@
           "kind": "role",
           "role": "button",
           "value": "Save"
+        },
+        {
+          "kind": "text",
+          "value": "Save"
         }
       ],
       "side_effect": true
@@ -176,7 +192,11 @@
           {
             "kind": "role",
             "role": "button",
-            "value": "Save"
+            "value": "Edit"
+          },
+          {
+            "kind": "text",
+            "value": "Edit"
           }
         ]
       },
@@ -235,14 +255,14 @@
   },
   "postconditions": [
     {
-      "kind": "visible",
+      "kind": "text_equals",
       "selectors": [
         {
-          "kind": "role",
-          "role": "button",
-          "value": "Save"
+          "kind": "css",
+          "value": "[data-name=\"name\"] div.field"
         }
-      ]
+      ],
+      "value": "${account_name}"
     }
   ],
   "preconditions": [],
```

#### `espocrm_lookup_account`

```diff
--- compiled.json
+++ corrected-workflow.json
@@ -23,6 +23,10 @@
         {
           "kind": "role",
           "role": "link",
+          "value": "Accounts"
+        },
+        {
+          "kind": "text",
           "value": "Accounts"
         }
       ],
@@ -74,6 +78,55 @@
           "kind": "role",
           "role": "link",
           "value": "${name}"
+        },
+        {
+          "kind": "text",
+          "value": "${name}"
+        }
+      ],
+      "side_effect": false
+    },
+    {
+      "condition": {
+        "kind": "visible",
+        "selectors": [
+          {
+            "kind": "role",
+            "role": "button",
+            "value": "Edit"
+          },
+          {
+            "kind": "text",
+            "value": "Edit"
+          }
+        ]
+      },
+      "depends_on": [
+        "click_business_record_link"
+      ],
+      "evidence": [
+        "event 7"
+      ],
+      "id": "wait_account_view",
+      "kind": "wait",
+      "retries": 0,
+      "side_effect": false
+    },
+    {
+      "depends_on": [
+        "wait_account_view"
+      ],
+      "evidence": [
+        "event 7"
+      ],
+      "id": "read_account_name",
+      "kind": "read_text",
+      "output": "account_name",
+      "retries": 0,
+      "selectors": [
+        {
+          "kind": "css",
+          "value": "[data-name=\"name\"] div.field"
         }
       ],
       "side_effect": false
@@ -89,7 +142,9 @@
   "id": "accounts-search-and-select",
   "name": "Accounts Search and Open Record",
   "objective": "Search for an account by name, then open its detail page.",
-  "outputs": [],
+  "outputs": [
+    "account_name"
+  ],
   "parameters": {
     "name": {
       "max_length": 256,
@@ -100,14 +155,14 @@
   },
  "postconditions": [
     {
-      "kind": "visible",
+      "kind": "text_equals",
       "selectors": [
         {
-          "kind": "role",
-          "role": "link",
-          "value": "${name}"
+          "kind": "css",
+          "value": "[data-name=\"name\"] div.field"
         }
-      ]
+      ],
+      "value": "${name}"
     }
   ],
   "preconditions": [],
```

## 5. Reproducibility

Run deterministic unit tests (no live services or OpenAI key required):

```sh
python -m pytest -q tests/test_cross_app_benchmark.py
python -m ruff check .
```

Run the live cross-application evaluation against running local Dolibarr (`18681`), EspoCRM (`18682`), and OpenAI credentials:

```sh
priv="<PRIVATE_ENV_DIR>"
common=(
  --dolibarr-env "$priv/dolibarr.env"
  --dolibarr-api-key-file "$priv/dolibarr-api-key"
  --espocrm-env "$priv/espocrm.env"
  --openai-env "$priv/openai.env"
  --run-tag CA04
)
python -m benchmarks.cross_app.harness "${common[@]}" seed
python -m benchmarks.cross_app.harness "${common[@]}" record
python -m benchmarks.cross_app.harness "${common[@]}" compile
python -m benchmarks.cross_app.harness "${common[@]}" verify
python -m benchmarks.cross_app.harness "${common[@]}" summarize
```

## Later Reruns With the Runtime Write Guard (`CA05`, `CA06`)

Both reruns used fresh data, new recordings, new compilations, the product compiler (`gpt-4.1`) and zero manual edits. Their artifacts are not committed.

- **`CA05`: 7 / 8 workflows compiled.** `espocrm_lookup_account` failed: the model twice classified the lookup as a read while the safety rule required a write, partly because the record name contained "Update". Verification stopped, so no run totals exist. The compiler now raises the classification to a reviewed write itself when the only doubtful steps are links or filled fields; doubtful buttons, destructive words and injection hints are still rejected.
- **`CA06`: 8 / 8 compiled (9 attempts, 35,307 tokens) and 35 / 40 runs confirmed.** All 6 application-refused writes returned `uncertain` with no record change, and all invalid or unapproved runs were refused. The five unconfirmed runs are again `espocrm_update_account`, whose inline save does not change the URL.

These are the same eight workflows used to develop the engine, so they are not held-out evidence.

## 6. Held-Out Application Evaluation (Kanboard)

This section reports the held-out evaluation implemented in [harness.py](../benchmarks/held_out/harness.py) against live **Kanboard (`kanboard/kanboard:latest`, v1.2.60)** running in an isolated Compose project (`workflowcapture-held-out-kanboard` on `http://127.0.0.1:18683`), with the pre-committed [plan.json](../benchmarks/held_out/plan.json), persisted artifacts under [observed/](../benchmarks/held_out/observed/summary.json), and unit tests in [test_held_out_benchmark.py](../tests/test_held_out_benchmark.py).

> **Scope & Claims:**
> - **Frozen engine:** Evaluated against `workflowcapture/`, `apps/`, and `infrastructure/` frozen at `origin/integration` with zero engine modifications.
> - **Reuse of the generic engine (measured here):** All four workflows ran through the unmodified generic engine (`Recorder`, `OpenAICompatibleProvider(model="gpt-4.1")` + `compile_recording`, `Workflow`, and `execute`) with zero application-specific logic inside `workflowcapture/`. Kanboard was never used during engine development.
> - **Knowledge transfer between applications (NOT measured):** This evaluation **does not** test or demonstrate knowledge transfer from Dolibarr or EspoCRM to Kanboard (`retrieval=None`, independent recording and compilation per workflow against Kanboard's own DOM and routes).
> - **No manual edits or extra retries:** Each recording was compiled once with `compile_recording` (`gpt-4.1`) allowing only the product's built-in 1-retry correction loop, with zero manual edits to compiled workflows and raw results reported as observed.

> - **Engine version:** The engine was frozen at `97f2cca`. The recovery fixes in section 7 were merged afterwards and were not used here. The results were not rerun.
> - **Reading the result:** Only 3 of 12 planned runs were confirmed. Reuse on a new application is therefore partial: writes that leave the page address unchanged are applied but not confirmed, and one of four workflows did not compile.

### Held-Out Plan (`benchmarks/held_out/plan.json`)

Four workflows were fixed before the first run, each with 3 unseen parameter sets disjoint from the demonstration, plus 1 schema-valid application-refused input per write workflow, all judged independently via Kanboard's JSON-RPC API (`http://127.0.0.1:18683/jsonrpc.php`):

| Workflow ID | Category | Spec Risk | Demonstration Flow | Application-Refused Input (Writes) | JSON-RPC Criteria |
|---|---|---|---|---|---|
| `kanboard_create_project` | Create project | `write` | Dashboard -> `New project` -> fill `name`, `identifier` -> `Save` | `identifier="BAD-IDENT!"` (`This value must be alphanumeric`) | `getAllProjects` adds project with exact fields; unrelated projects unchanged |
| `kanboard_create_task` | Create task | `write` | `/board/1` -> `+` add-task modal -> fill `title`, `description`, `time_estimated` -> `Save` | `time_estimated="not-a-number"` (`This value must be numeric`) | `getAllTasks` adds task with exact fields; unrelated tasks unchanged |
| `kanboard_edit_task` | Edit task | `write` | `/list/1` -> open task -> `Edit the task` modal -> update `description`, `time_estimated` -> `Save` | `time_estimated="not-a-number"` (`This value must be numeric`) | `getAllTasks` updates target task; all other tasks unchanged |
| `kanboard_find_task` | Find task | `read` | `/list/1` -> fill `#form-search`, press `Enter` -> open matching task link | n/a (`read`) | `getAllTasks` unchanged; browser lands on `/task/<id>` |

### Raw Held-Out Results (`gpt-4.1`, Frozen Engine, Zero Manual Edits)

| Workflow ID | Spec Risk | Compiled Risk | Recorded Events | Compile Status | Attempts | Compile Duration (s) | Tokens (Total / Final) | Postcondition | Product-Confirmed Passed | JSON-RPC State Applied | Invalid Rejected | Unapproved Refused | Rejected-by-App Check |
|---|---|---|---:|---|---:|---:|---:|---|---:|---:|---|---|---|
| `kanboard_create_project` | `write` | `write` | 7 | `succeeded` | 1 | 6.414 | 3,538 / 3,538 | `url_template`: `http://127.0.0.1:18683/project/*` | **3 / 3** (`100%`) | 3 / 3 | yes | yes | `uncertain` (`jsonrpc_unchanged=True`, passed) |
| `kanboard_create_task` | `write` | `write` | 8 | `succeeded` | 1 | 6.658 | 3,764 / 3,764 | `none` (warning: form URL indistinguishable) | **0 / 3** (`3/3 uncertain`) | 3 / 3 | yes | yes | `uncertain` (`jsonrpc_unchanged=True`, passed) |
| `kanboard_edit_task` | `write` | `write` | 9 | `succeeded` | 1 | 8.917 | 4,027 / 4,027 | `none` (warning: form URL indistinguishable) | **0 / 3** (`3/3 uncertain`) | 3 / 3 | yes | yes | `uncertain` (`jsonrpc_unchanged=True`, passed) |
| `kanboard_find_task` | `read` | n/a | 6 | **`failed`** | 2 | 8.821 | 6,370 / 3,292 | n/a | **0 / 3** (not run) | n/a | n/a | n/a | n/a |
| **Total** | **3W / 1R** | **3W / 0R** | **30** | **3 / 4** | **5** | **30.810** | **17,699 / 14,621** | **1 / 3 writes templated** | **3 / 12 (25.0%)** | **9 / 9 executed** | **3 / 3** | **3 / 3** | **3 / 3 passed** |

### Raw Failures and Root Causes

1. **`kanboard_create_task` (`0 / 3` product-confirmed; `3 / 3` JSON-RPC verified) and `kanboard_edit_task` (`0 / 3` product-confirmed; `3 / 3` JSON-RPC verified):**
   - Both workflows compiled on attempt 1 with `postconditions: []` and emitted `"Could not derive URL postcondition: resulting URL cannot be told apart from the form URL."`
   - Kanboard opens task creation (`#modal-content` over `/board/1`) and task editing (`#modal-content` over `/task/<id>`) in AJAX modals whose submission closes the modal without transitioning to a distinct URL. Because the frozen engine only derives deterministic postconditions from post-write `navigation_source="ui"` URL transitions, `execute()` observed no satisfied postcondition after `Save`, honestly returned `status="uncertain"` (`"write dispatched but not confirmed"`) on all `6 / 6` positive runs even though JSON-RPC `getAllTasks` confirmed every write applied cleanly with all unrelated tasks unchanged.
   - This reproduces on a held-out application the exact modal/inline-save postcondition gap previously seen on `espocrm_update_account`.
2. **`kanboard_find_task` (compilation failed after 2 product attempts):**
   - Kanboard's `#form-search` filter box is pre-populated with `"status:open"`. During demonstration recording, `Recorder` captured event 3 (`fill` on `#form-search`) with `"value": "status:openHeldOut Lookup Task 00"`, followed by a `native` navigation triggered by `Enter` (which `Recorder` does not record as an explicit action) and event 5 (`click` on link `"HeldOut Lookup Task 00"`).
   - When `gpt-4.1` parameterized event 3's `fill` as `"${name}"`, the compiler's `_collect_param_literals` bound `${name}` to `"status:openHeldOut Lookup Task 00"`, which failed `_match_selector_to_recorded` against event 5's link selector `"HeldOut Lookup Task 00"` across both of `compile_recording`'s attempts (`action 'click_task_link' selector(s) ... not recorded in cited capture event [5]`).

### Reproducibility (Held-Out Kanboard)

Run deterministic unit tests (no live Kanboard or OpenAI key required):

```sh
python -m pytest -q tests/test_held_out_benchmark.py
```

Run the live held-out Kanboard evaluation:

```sh
docker compose -p workflowcapture-held-out-kanboard -f benchmarks/held_out/compose.yml up -d --wait
export KANBOARD_USERNAME=<user> KANBOARD_PASSWORD=<pass>
python -m benchmarks.held_out.harness seed
python -m benchmarks.held_out.harness record
python -m benchmarks.held_out.harness --openai-env <PRIVATE_ENV_DIR>/openai.env --model gpt-4.1 compile
python -m benchmarks.held_out.harness verify
python -m benchmarks.held_out.harness summarize
docker compose -p workflowcapture-held-out-kanboard -f benchmarks/held_out/compose.yml down -v
```

## 7. Release Verification

A verifier that built none of the product checked `97f2cca` in a fresh container deployment against live Dolibarr. Recording, compilation, two parameterised runs, a refused save, persistence across a restart, graph retrieval, project isolation and the 15 earlier security findings passed. **Selector recovery failed**: when an edited workflow version was the broken one, search returned only that version, so no usable selector was offered.

After the fix (`1f0efa2`), the same scripts were rerun in a new deployment. This second run was made by the author of the fix, so it is not independent.

| Check | Result after the fix |
|---|---|
| Record, compile (`gpt-4.1`), two runs with new values | Both `succeeded`; REST found one matching customer for each |
| Save refused by Dolibarr (invalid email) | `uncertain`, no record |
| Stack restart | Workflows, runs and events unchanged |
| Broken selector in a later workflow version | Repaired from version 1, `succeeded`, one record |
| Worker killed after the write, restarted once at once | `uncertain` after 339 seconds, one record |
| Security findings | 15 of 15 closed |

The recorder never stores passwords. In this workflow the verifier therefore added a password parameter and one password step in the web editor before running it. In the first repeat, two checks did not run because the script did not supply the login name, which the model had also made a parameter; that input was added and the script was rerun.
