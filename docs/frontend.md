# Web application

`apps/web` is a React and TypeScript application built with Vite. It uses only the public [HTTP API](api.md) and has no UI, routing or state library.

## Pages

| Address | Purpose |
| --- | --- |
| `/workflows` | Every workflow with its effect, last outcome and recent runs |
| `/workflows/:id` | Steps, inputs, and what a run needs. `?version=` opens an earlier version |
| `/workflows/:id/run` | Enter values, review, and approve. `?from=<run id>` copies the values of an earlier run |
| `/workflows/:id/runs` | Runs of one workflow |
| `/workflows/:id/versions` | Compare two versions field by field |
| `/workflows/:id/edit` | Edit a draft and save it as a new version |
| `/runs` | All runs, filtered by status, workflow and version |
| `/runs/:id` | One run, live while it is active |
| `/runs/compare` | Two runs side by side |
| `/recordings` | Import a recording, preview it, compile it and save the result |
| `/search` | Search recorded steps, with the vector-only results beside them |
| `/audit` | Project audit events |
| `/settings` | Connection, server status and disconnect |

Refresh, back and shared links work on every page. Input values never appear in an address.

## Running a workflow

1. **Values.** Inputs appear in the order the steps use them and are checked against the workflow's rules. Secrets are hidden while typing.
2. **Review and approve.** Workflows that save data, or that ask for a review, show the values, the site, the steps that write and how the save will be confirmed. Nothing is sent until **Approve and run** is selected.
3. **Run.** The page follows each step and ends with the confirmation. A run that could not be confirmed is shown as uncertain, never as successful, with advice to check the application before running it again.

A run always uses a saved version. Edits live in a separate draft, and leaving a changed draft asks first.

An optional text input left blank is sent as empty text when a step uses it, because the worker cannot fill a field with a value it was not given. If the input's rules do not allow empty text, the form asks for a value.

The API records approval when a run is created. There is no queue of pending approvals and no way to cancel a run, so the interface offers neither.

## Security

- The project ID and key are kept in `sessionStorage` for the current tab and sent only as request headers.
- Values of sensitive inputs are hidden in the review, on run pages and in comparisons. They are not copied when a run is repeated.
- Imported recordings are shown as the redacted copy returned by the server. The original text is discarded after the import.

## Source layout

| Directory | Contents |
| --- | --- |
| `src/lib/` | API client, router, session, input checks, and the logic that describes workflows, runs and changes |
| `src/ui/` | Shared components and `styles.css`, which defines the design tokens |
| `src/features/` | Pages, grouped by area |
| `src/test/` | Tests that drive the whole application against a scripted API, and unit tests for `src/lib/` |

### Design rules

- Petrol is the interface colour. Green, amber, red and blue are used only for run outcomes, always with an icon and a word.
- The step track shows a workflow, a live run and a finished run in the same form.
- Monospace text marks exact values: addresses, selectors, IDs and inputs.
- Layouts change at 1080 and 760 pixels. On phones, tables become stacked rows.

The typefaces are Atkinson Hyperlegible Next and Mono, served with the application.

## Configuration

- `VITE_API_BASE_URL`: API address. Empty by default, which uses the address that serves the application.
- `WORKFLOWCAPTURE_API_PROXY`: API address used by the development server. Defaults to `http://127.0.0.1:8000`.

## Development

Requires Node.js 22. Run from `apps/web`:

```bash
npm ci
npm run dev
npm test
npm run build
```
