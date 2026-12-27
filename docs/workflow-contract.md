# Workflow contract v1

Python modules live in `workflowcapture/`. JSON uses snake_case. Playwright APIs are asynchronous. Generic modules must never import demo code.

## Recording

The browser recorder exposes `Recorder(allowed_origins: set[str])`, `await recorder.start(context)`, and `await recorder.stop() -> dict`. Start before visiting the first page. Export `{version: "1", id: string, events: Event[]}` with events `{kind: "navigate" | "click" | "fill" | "select", url: string, timestamp: number, selectors?: Selector[], value?: string, context?: object}`. Explicit goto and redirects resulting from UI actions both appear in capture, with `context.navigation_source` identifying transitions when possible. Never record passwords, hidden/token fields, URL credentials, or unapproved origins. Coalesce consecutive edits to the same field.

## Selectors

`Selector = {kind: "role" | "label" | "text" | "css", value: string, role?: string}`. For role selectors value is the exact accessible name and role is required. CSS entries are opaque Playwright CSS strings. Each action can provide ordered alternatives. Resolution requires a unique actionable match.

## Workflow

`workflowcapture.schema` exports Pydantic `Workflow`, `Action`, `Selector`, `Condition` and `Parameter`. Workflow shape is `{version:"1", id, name, objective, parameters: {name: Parameter}, outputs: string[], actions: Action[], preconditions: Condition[], postconditions: Condition[], evidence: string[], risk: "read"|"write", review_required: boolean}`. Parameter shape is `{type:"string"|"integer"|"number"|"boolean", required:boolean, default?: scalar, min_length?: integer, max_length?: integer, pattern?: string, choices?: scalar[]}`.

Action shape is `{id, kind, selectors?:Selector[], value?:scalar, url?:string, output?:string, depends_on?:string[], timeout_ms?:integer, retries?:integer, condition?: Condition, postcondition?: Condition, then?:string, otherwise?:string, side_effect?:boolean, evidence?:string[]}`. Kind is navigate, click, fill, select, read_text, extract, wait, assert, assign, or branch. References use `${name}` with earlier declared inputs or outputs. Branch jumps may only advance to later actions. Condition shape is `{kind:"visible"|"text_equals"|"url_equals"|"variable_equals", selectors?:Selector[], value?:scalar, variable?:string}`. Text equality uses stripped text. Extract v1 reads text from named fields if supported, otherwise reads one selector into a structured result. Side effects require a workflow marked write and review, and must never be retried after uncertain dispatch. `Workflow.bind_inputs(inputs: dict) -> dict` validates and applies defaults before browser work. Default empty arrays and dictionaries where appropriate. Reject undeclared action vocabulary and extra fields.

## Compile and execute

`await compile_recording(recording: dict, provider, retrieval: list[dict] | None = None) -> Compilation` in `workflowcapture.compiler`. Compilation exposes `.workflow`, `.decisions`, `.warnings`, `.usage`. Providers include `PiProvider()` and a configurable OpenAI-compatible provider. Deterministic provider inputs belong in tests. Treat all capture/retrieval content as untrusted. Pi semantic calls disable execution tools and use an upper wall-clock bound. The OpenAI-compatible provider sends bounded `max_completion_tokens`, records returned usage, and does not fall back to another provider. Correction is bounded and all output validated.

`await execute(workflow: Workflow, inputs: dict, page: Page, *, allowed_origins: set[str], approved: bool = False, evidence_dir: Path | None = None, on_event=None) -> ExecutionResult` in `workflowcapture.executor`. Result exposes `.status` (`succeeded` or `failed`), `.outputs`, `.events`, and `.error`. Input validation is before browser work. Callbacks receive action events. A failed write with uncertain outcome must stop without repeat dispatch. Restrict network/navigation to configured exact origins.
